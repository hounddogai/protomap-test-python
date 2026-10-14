"""Default experiment thresholds: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class DefaultExperimentThresholdStatus(StrEnum):
    """Where a default experiment threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultExperimentThreshold:
    """A default experiment threshold as the experiment team keeps it."""

    code: str
    label: str
    name: str
    starts_at: int
    sample_rate: float
    partition: str
    grace_days: int
    attempts: int
    margin: float
    watermark: int
    status: DefaultExperimentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExperimentThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultExperimentThresholdStatus) -> bool:
        match self.status:
            case DefaultExperimentThresholdStatus.NEW:
                return next_ == DefaultExperimentThresholdStatus.QUEUED or next_ == DefaultExperimentThresholdStatus.FAILED
            case DefaultExperimentThresholdStatus.QUEUED:
                return next_ == DefaultExperimentThresholdStatus.RUNNING
            case DefaultExperimentThresholdStatus.RUNNING:
                return next_ == DefaultExperimentThresholdStatus.FAILED
            case DefaultExperimentThresholdStatus.DONE:
                return next_ == DefaultExperimentThresholdStatus.FAILED
        return False

    def move_to(self, next_: DefaultExperimentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default experiment threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default experiment threshold'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.starts_at) - self.margin, 2)

    def copy(self) -> DefaultExperimentThreshold:
        return DefaultExperimentThreshold(
            code=self.code,
            label=self.label,
            name=self.name,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            partition=self.partition,
            grace_days=self.grace_days,
            attempts=self.attempts,
            margin=self.margin,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_experiment_threshold(code: str, label: str) -> DefaultExperimentThreshold:
    """Starts a default experiment threshold in status new."""
    return DefaultExperimentThreshold(
        code=code,
        label=label,
        name="",
        starts_at=0,
        sample_rate=0.0,
        partition="",
        grace_days=0,
        attempts=0,
        margin=0.0,
        watermark=0,
        status=DefaultExperimentThresholdStatus.NEW,
    )


class DefaultExperimentThresholdRule(Protocol):
    """A rule a default experiment threshold must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExperimentThreshold) -> list[str]: ...


@dataclass
class DefaultExperimentThresholdCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExperimentThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExperimentThresholdAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExperimentThreshold) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExperimentThresholdLabelLengthRule:
    max_length: int

    def check(self, item: DefaultExperimentThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExperimentThresholdRequiredNameRule:
    message: str

    def check(self, item: DefaultExperimentThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExperimentThresholdRequiredPartitionRule:
    message: str

    def check(self, item: DefaultExperimentThreshold) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExperimentThresholdSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExperimentThreshold) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class DefaultExperimentThresholdValidator:
    """Runs every rule of a default experiment threshold."""

    rules: list[DefaultExperimentThresholdRule]

    def validate(self, item: DefaultExperimentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExperimentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExperimentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_experiment_threshold_validator() -> DefaultExperimentThresholdValidator:
    return DefaultExperimentThresholdValidator(
        rules=[DefaultExperimentThresholdCodePrefixRule(prefix="ACM"), DefaultExperimentThresholdAttemptsRangeRule(min=64, max=120), DefaultExperimentThresholdLabelLengthRule(max_length=86400), DefaultExperimentThresholdRequiredNameRule(message="default experiment threshold needs a value"), DefaultExperimentThresholdRequiredPartitionRule(message="default experiment threshold needs this field"), DefaultExperimentThresholdSampleRateRangeRule(min=8.3, max=575.2)],
    )


class DefaultExperimentThresholdStore(Protocol):
    """Keeps default experiment thresholds by code."""

    def find(self, code: str) -> DefaultExperimentThreshold | None: ...

    def save(self, item: DefaultExperimentThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExperimentThreshold]: ...


@dataclass
class MemoryDefaultExperimentThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExperimentThreshold]
    order: list[str]

    def find(self, code: str) -> DefaultExperimentThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExperimentThreshold) -> None:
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

    def list(self) -> list[DefaultExperimentThreshold]:
        out: list[DefaultExperimentThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_experiment_threshold_store() -> DefaultExperimentThresholdStore:
    return MemoryDefaultExperimentThresholdStore(items={}, order=[])


@dataclass
class CachedDefaultExperimentThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExperimentThresholdStore
    entries: dict[str, DefaultExperimentThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExperimentThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExperimentThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExperimentThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExperimentThreshold]:
        return self.inner.list()


def new_cached_default_experiment_threshold_store(
    inner: MemoryDefaultExperimentThresholdStore,
    ttl: int,
    clock: Clock,
) -> DefaultExperimentThresholdStore:
    return CachedDefaultExperimentThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExperimentThresholdQuery:
    """Selects default experiment thresholds. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExperimentThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExperimentThreshold]) -> list[DefaultExperimentThreshold]:
        matched: list[DefaultExperimentThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_experiment_thresholds(
    store: DefaultExperimentThresholdStore,
    query: DefaultExperimentThresholdQuery,
) -> list[DefaultExperimentThreshold]:
    return query.apply(store.list())


@dataclass
class DefaultExperimentThresholdView:
    """How screens and exports show a default experiment threshold."""

    code: str
    label_text: str
    name_text: str
    starts_at: str
    sample_rate: str
    partition: str
    grace_days: str
    attempts_text: str
    margin: str
    watermark_text: str
    status_label: str


def to_default_experiment_threshold_view(item: DefaultExperimentThreshold) -> DefaultExperimentThresholdView:
    return DefaultExperimentThresholdView(
        code=item.code,
        label_text=item.label,
        name_text=truncate(item.name, 80),
        starts_at=str(item.starts_at),
        sample_rate=format(item.sample_rate, ".2f"),
        partition=item.partition,
        grace_days=str(item.grace_days),
        attempts_text=str(item.attempts),
        margin=format(item.margin, ".2f"),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_default_experiment_threshold_views(
    items: list[DefaultExperimentThreshold],
) -> list[DefaultExperimentThresholdView]:
    views: list[DefaultExperimentThresholdView] = []
    for item in items:
        views.append(to_default_experiment_threshold_view(item))
    return views


def sum_default_experiment_threshold_view(view: DefaultExperimentThresholdView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_starts_at) + parsed_sample_rate + float(parsed_grace_days)


def default_experiment_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_experiment_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
