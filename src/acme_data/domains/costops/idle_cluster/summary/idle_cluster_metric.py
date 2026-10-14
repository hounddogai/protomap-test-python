"""Idle cluster metrics: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class IdleClusterMetricStatus(StrEnum):
    """Where a idle cluster metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IdleClusterMetric:
    """The record of a idle cluster metric and its current status."""

    code: str
    title: str
    column: str
    capacity: int
    channel: str
    retries: int
    revision: int
    priority: int
    job_id: str
    label: str
    visible: bool
    status: IdleClusterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IdleClusterMetricStatus) -> bool:
        match self.status:
            case IdleClusterMetricStatus.PROPOSED:
                return next_ == IdleClusterMetricStatus.APPROVED
            case IdleClusterMetricStatus.APPROVED:
                match next_:
                    case IdleClusterMetricStatus.REJECTED | IdleClusterMetricStatus.WITHDRAWN:
                        return True
                return False
            case IdleClusterMetricStatus.REJECTED:
                match next_:
                    case IdleClusterMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(float(self.priority) + float(self.retries), 2)

    def copy(self) -> IdleClusterMetric:
        return IdleClusterMetric(
            code=self.code,
            title=self.title,
            column=self.column,
            capacity=self.capacity,
            channel=self.channel,
            retries=self.retries,
            revision=self.revision,
            priority=self.priority,
            job_id=self.job_id,
            label=self.label,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_idle_cluster_metric(code: str, title: str) -> IdleClusterMetric:
    """Starts a idle cluster metric in status proposed."""
    return IdleClusterMetric(
        code=code,
        title=title,
        column="",
        capacity=0,
        channel="",
        retries=0,
        revision=0,
        priority=0,
        job_id="",
        label="",
        visible=False,
        status=IdleClusterMetricStatus.PROPOSED,
    )


class IdleClusterMetricRule(Protocol):
    """A rule a idle cluster metric must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterMetric) -> list[str]: ...


@dataclass
class IdleClusterMetricCapacityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterMetric) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterMetricRevisionRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterMetric) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterMetricColumnLengthRule:
    max_length: int

    def check(self, item: IdleClusterMetric) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterMetricValidator:
    """Runs every rule of a idle cluster metric."""

    rules: list[IdleClusterMetricRule]

    def validate(self, item: IdleClusterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_metric_validator() -> IdleClusterMetricValidator:
    return IdleClusterMetricValidator(
        rules=[IdleClusterMetricCapacityRangeRule(min=255, max=255), IdleClusterMetricRevisionRangeRule(min=32, max=3600), IdleClusterMetricColumnLengthRule(max_length=1000)],
    )


class IdleClusterMetricStore(Protocol):
    """Keeps idle cluster metrics by code."""

    def find(self, code: str) -> IdleClusterMetric | None: ...

    def save(self, item: IdleClusterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterMetric]: ...


@dataclass
class MemoryIdleClusterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterMetric]
    order: list[str]

    def find(self, code: str) -> IdleClusterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterMetric) -> None:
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

    def list(self) -> list[IdleClusterMetric]:
        out: list[IdleClusterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_metric_store() -> IdleClusterMetricStore:
    return MemoryIdleClusterMetricStore(items={}, order=[])


@dataclass
class CachedIdleClusterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterMetricStore
    entries: dict[str, IdleClusterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterMetric]:
        return self.inner.list()


def new_cached_idle_cluster_metric_store(
    inner: MemoryIdleClusterMetricStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterMetricStore:
    return CachedIdleClusterMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterMetricQuery:
    """Selects idle cluster metrics. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterMetric) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterMetric]) -> list[IdleClusterMetric]:
        matched: list[IdleClusterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_metrics(
    store: IdleClusterMetricStore,
    query: IdleClusterMetricQuery,
) -> list[IdleClusterMetric]:
    return query.apply(store.list())


@dataclass
class IdleClusterMetricCoordinator:
    """Moves idle cluster metrics through their life cycle and keeps a journal of what it did."""

    store: IdleClusterMetricStore
    validator: IdleClusterMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_idle_cluster_metric_coordinator(
    store: IdleClusterMetricStore,
    clock: Clock,
) -> IdleClusterMetricCoordinator:
    return IdleClusterMetricCoordinator(
        store=store,
        validator=default_idle_cluster_metric_validator(),
        clock=clock,
        journal=[],
    )


def idle_cluster_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_idle_cluster_metric(score: float) -> str:
    """Names the band a idle cluster metric score falls in."""
    if score < 28.5:
        return "medium"
    if score < 68.8:
        return "watch"
    return "critical"
