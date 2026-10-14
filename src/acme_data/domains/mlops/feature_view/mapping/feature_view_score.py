"""Feature view scores: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FeatureViewScoreStatus(StrEnum):
    """Where a feature view score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FeatureViewScore:
    """The record of a feature view score and its current status."""

    code: str
    label: str
    revision: int
    priority: int
    bytes_scanned: int
    drift: float
    schema_version: int
    status: FeatureViewScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewScoreStatus) -> bool:
        match self.status:
            case FeatureViewScoreStatus.DRAFT:
                return next_ == FeatureViewScoreStatus.PENDING or next_ == FeatureViewScoreStatus.ACTIVE
            case FeatureViewScoreStatus.PENDING:
                return next_ == FeatureViewScoreStatus.SUSPENDED
            case FeatureViewScoreStatus.ACTIVE:
                match next_:
                    case FeatureViewScoreStatus.SUSPENDED:
                        return True
                return False
            case FeatureViewScoreStatus.SUSPENDED:
                match next_:
                    case FeatureViewScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.revision), 2)

    def copy(self) -> FeatureViewScore:
        return FeatureViewScore(
            code=self.code,
            label=self.label,
            revision=self.revision,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            drift=self.drift,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_score(code: str, label: str) -> FeatureViewScore:
    """Starts a feature view score in status draft."""
    return FeatureViewScore(
        code=code,
        label=label,
        revision=0,
        priority=0,
        bytes_scanned=0,
        drift=0.0,
        schema_version=0,
        status=FeatureViewScoreStatus.DRAFT,
    )


class FeatureViewScoreRule(Protocol):
    """A rule a feature view score must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewScore) -> list[str]: ...


@dataclass
class FeatureViewScoreRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewScoreLabelLengthRule:
    max_length: int

    def check(self, item: FeatureViewScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewScoreCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewScore) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewScorePriorityRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewScore) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewScoreValidator:
    """Runs every rule of a feature view score."""

    rules: list[FeatureViewScoreRule]

    def validate(self, item: FeatureViewScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_score_validator() -> FeatureViewScoreValidator:
    return FeatureViewScoreValidator(
        rules=[FeatureViewScoreRequiredCodeRule(message="feature view score needs a value"), FeatureViewScoreLabelLengthRule(max_length=64), FeatureViewScoreCodeLengthRule(max_length=80), FeatureViewScoreDriftRangeRule(min=3.0, max=4639.6), FeatureViewScorePriorityRangeRule(min=80, max=86400)],
    )


class FeatureViewScoreStore(Protocol):
    """Keeps feature view scores by code."""

    def find(self, code: str) -> FeatureViewScore | None: ...

    def save(self, item: FeatureViewScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewScore]: ...


@dataclass
class MemoryFeatureViewScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewScore]
    order: list[str]

    def find(self, code: str) -> FeatureViewScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewScore) -> None:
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

    def list(self) -> list[FeatureViewScore]:
        out: list[FeatureViewScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_score_store() -> FeatureViewScoreStore:
    return MemoryFeatureViewScoreStore(items={}, order=[])


@dataclass
class CachedFeatureViewScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewScoreStore
    entries: dict[str, FeatureViewScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewScore]:
        return self.inner.list()


def new_cached_feature_view_score_store(
    inner: MemoryFeatureViewScoreStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewScoreStore:
    return CachedFeatureViewScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewScoreQuery:
    """Selects feature view scores. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewScore]) -> list[FeatureViewScore]:
        matched: list[FeatureViewScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_scores(store: FeatureViewScoreStore, query: FeatureViewScoreQuery) -> list[FeatureViewScore]:
    return query.apply(store.list())


@dataclass
class FeatureViewScoreView:
    """How screens and exports show a feature view score."""

    code_text: str
    label: str
    revision: str
    priority: str
    bytes_scanned_text: str
    drift: str
    schema_version: str
    status_label: str


def to_feature_view_score_view(item: FeatureViewScore) -> FeatureViewScoreView:
    return FeatureViewScoreView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 64),
        revision=str(item.revision),
        priority=str(item.priority),
        bytes_scanned_text=str(item.bytes_scanned),
        drift=format(item.drift, ".2f"),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_score_views(items: list[FeatureViewScore]) -> list[FeatureViewScoreView]:
    views: list[FeatureViewScoreView] = []
    for item in items:
        views.append(to_feature_view_score_view(item))
    return views


def sum_feature_view_score_view(view: FeatureViewScoreView) -> float:
    parsed_revision = int(view.revision)
    parsed_priority = int(view.priority)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_revision) + float(parsed_priority) + float(parsed_bytes_scanned)


@dataclass
class FeatureViewScoreCoordinator:
    """Moves feature view scores through their life cycle and keeps a journal of what it did."""

    store: FeatureViewScoreStore
    validator: FeatureViewScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view score {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_feature_view_score_coordinator(store: FeatureViewScoreStore, clock: Clock) -> FeatureViewScoreCoordinator:
    return FeatureViewScoreCoordinator(
        store=store,
        validator=default_feature_view_score_validator(),
        clock=clock,
        journal=[],
    )


def merge_feature_view_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_feature_view_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
