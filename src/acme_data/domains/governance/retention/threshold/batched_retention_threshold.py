"""Batched retention thresholds: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedRetentionThresholdStatus(StrEnum):
    """Where a batched retention threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedRetentionThreshold:
    """One batched retention threshold, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    score: float
    model_id: str
    revision: int
    status: BatchedRetentionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionThresholdStatus) -> bool:
        match self.status:
            case BatchedRetentionThresholdStatus.NEW:
                match next_:
                    case BatchedRetentionThresholdStatus.FAILED:
                        return True
                return False
            case BatchedRetentionThresholdStatus.QUEUED:
                return next_ == BatchedRetentionThresholdStatus.DONE
            case BatchedRetentionThresholdStatus.RUNNING:
                return next_ == BatchedRetentionThresholdStatus.FAILED
            case BatchedRetentionThresholdStatus.DONE:
                match next_:
                    case BatchedRetentionThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRetentionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.revision) + self.score, 2)

    def copy(self) -> BatchedRetentionThreshold:
        return BatchedRetentionThreshold(
            code=self.code,
            label=self.label,
            currency=self.currency,
            score=self.score,
            model_id=self.model_id,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_retention_threshold(code: str, label: str) -> BatchedRetentionThreshold:
    """Starts a batched retention threshold in status new."""
    return BatchedRetentionThreshold(
        code=code,
        label=label,
        currency="",
        score=0.0,
        model_id="",
        revision=0,
        status=BatchedRetentionThresholdStatus.NEW,
    )


class BatchedRetentionThresholdRule(Protocol):
    """A rule a batched retention threshold must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionThreshold) -> list[str]: ...


@dataclass
class BatchedRetentionThresholdCodeLengthRule:
    max_length: int

    def check(self, item: BatchedRetentionThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRetentionThresholdAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: BatchedRetentionThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is missing"]
        return []


@dataclass
class BatchedRetentionThresholdRequiredModelIdRule:
    message: str

    def check(self, item: BatchedRetentionThreshold) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionThresholdRequiredCurrencyRule:
    message: str

    def check(self, item: BatchedRetentionThreshold) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionThresholdScoreRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRetentionThreshold) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionThresholdRequiredCodeRule:
    message: str

    def check(self, item: BatchedRetentionThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionThresholdValidator:
    """Runs every rule of a batched retention threshold."""

    rules: list[BatchedRetentionThresholdRule]

    def validate(self, item: BatchedRetentionThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRetentionThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_threshold_validator() -> BatchedRetentionThresholdValidator:
    return BatchedRetentionThresholdValidator(
        rules=[BatchedRetentionThresholdCodeLengthRule(max_length=1000), BatchedRetentionThresholdAllowedCurrencyRule(allowed=[]), BatchedRetentionThresholdRequiredModelIdRule(message="batched retention threshold needs this field"), BatchedRetentionThresholdRequiredCurrencyRule(message="batched retention threshold needs this field"), BatchedRetentionThresholdScoreRangeRule(min=9.0, max=4617.3), BatchedRetentionThresholdRequiredCodeRule(message="batched retention threshold needs an entry")],
    )


class BatchedRetentionThresholdStore(Protocol):
    """Keeps batched retention thresholds by code."""

    def find(self, code: str) -> BatchedRetentionThreshold | None: ...

    def save(self, item: BatchedRetentionThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionThreshold]: ...


@dataclass
class MemoryBatchedRetentionThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionThreshold]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionThreshold) -> None:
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

    def list(self) -> list[BatchedRetentionThreshold]:
        out: list[BatchedRetentionThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_threshold_store() -> BatchedRetentionThresholdStore:
    return MemoryBatchedRetentionThresholdStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionThresholdStore
    entries: dict[str, BatchedRetentionThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionThreshold]:
        return self.inner.list()


def new_cached_batched_retention_threshold_store(
    inner: MemoryBatchedRetentionThresholdStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionThresholdStore:
    return CachedBatchedRetentionThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionThresholdQuery:
    """Selects batched retention thresholds. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionThreshold]) -> list[BatchedRetentionThreshold]:
        matched: list[BatchedRetentionThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_thresholds(
    store: BatchedRetentionThresholdStore,
    query: BatchedRetentionThresholdQuery,
) -> list[BatchedRetentionThreshold]:
    return query.apply(store.list())


@dataclass
class BatchedRetentionThresholdView:
    """How screens and exports show a batched retention threshold."""

    code: str
    label: str
    currency: str
    score: str
    model_id_text: str
    revision_text: str
    status_label: str


def to_batched_retention_threshold_view(item: BatchedRetentionThreshold) -> BatchedRetentionThresholdView:
    return BatchedRetentionThresholdView(
        code=item.code,
        label=truncate(item.label, 80),
        currency=truncate(item.currency, 64),
        score=format(item.score, ".2f"),
        model_id_text=truncate(item.model_id, 40),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_batched_retention_threshold_views(
    items: list[BatchedRetentionThreshold],
) -> list[BatchedRetentionThresholdView]:
    views: list[BatchedRetentionThresholdView] = []
    for item in items:
        views.append(to_batched_retention_threshold_view(item))
    return views


def sum_batched_retention_threshold_view(view: BatchedRetentionThresholdView) -> float:
    parsed_score = float(view.score)
    parsed_revision = int(view.revision_text)
    return parsed_score + float(parsed_revision)


def normalize_batched_retention_threshold_code(code: str) -> str:
    """Puts a batched retention threshold code in its canonical BRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRT-"):
        return clean
    return f"BRT-{clean.replace(' ', '-')}"


def batched_retention_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def batched_retention_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
