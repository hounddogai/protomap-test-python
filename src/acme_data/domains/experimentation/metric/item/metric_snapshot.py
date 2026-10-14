"""Metric snapshots: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.targets.guardrail_claim import guardrail_claim_bucket
from acme_data.domains.experimentation.guardrail.targets.guardrail_notice import GuardrailNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricSnapshotStatus(StrEnum):
    """Where a metric snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricSnapshot:
    """One metric snapshot, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    expires_at: int
    created_at: int
    capacity: int
    freshness_hours: int
    approved: bool
    minimum: float
    column: str
    ceiling: float
    status: MetricSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricSnapshotStatus) -> bool:
        match self.status:
            case MetricSnapshotStatus.IDLE:
                return next_ == MetricSnapshotStatus.WARMING
            case MetricSnapshotStatus.WARMING:
                match next_:
                    case MetricSnapshotStatus.READY | MetricSnapshotStatus.STOPPED:
                        return True
                return False
            case MetricSnapshotStatus.READY:
                match next_:
                    case MetricSnapshotStatus.DRAINING | MetricSnapshotStatus.STOPPED:
                        return True
                return False
            case MetricSnapshotStatus.DRAINING:
                return next_ == MetricSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: MetricSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(self.ceiling - float(self.expires_at), 2)

    def copy(self) -> MetricSnapshot:
        return MetricSnapshot(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            expires_at=self.expires_at,
            created_at=self.created_at,
            capacity=self.capacity,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            minimum=self.minimum,
            column=self.column,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_snapshot(code: str, title: str) -> MetricSnapshot:
    """Starts a metric snapshot in status idle."""
    return MetricSnapshot(
        code=code,
        title=title,
        reviewer="",
        expires_at=0,
        created_at=0,
        capacity=0,
        freshness_hours=0,
        approved=False,
        minimum=0.0,
        column="",
        ceiling=0.0,
        status=MetricSnapshotStatus.IDLE,
    )


class MetricSnapshotRule(Protocol):
    """A rule a metric snapshot must pass. Check returns its problems, or none."""

    def check(self, item: MetricSnapshot) -> list[str]: ...


@dataclass
class MetricSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MetricSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class MetricSnapshotRequiredColumnRule:
    message: str

    def check(self, item: MetricSnapshot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricSnapshotApprovedGuardRule:
    limit: int

    def check(self, item: MetricSnapshot) -> list[str]:
        if item.approved and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class MetricSnapshotCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MetricSnapshot) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class MetricSnapshotValidator:
    """Runs every rule of a metric snapshot."""

    rules: list[MetricSnapshotRule]

    def validate(self, item: MetricSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_snapshot_validator() -> MetricSnapshotValidator:
    return MetricSnapshotValidator(
        rules=[MetricSnapshotAllowedCodeRule(allowed=[]), MetricSnapshotRequiredColumnRule(message="metric snapshot needs this field"), MetricSnapshotApprovedGuardRule(limit=80), MetricSnapshotCreatedAtRangeRule(min=1000, max=86400)],
    )


class MetricSnapshotStore(Protocol):
    """Keeps metric snapshots by code."""

    def find(self, code: str) -> MetricSnapshot | None: ...

    def save(self, item: MetricSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricSnapshot]: ...


@dataclass
class MemoryMetricSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricSnapshot]
    order: list[str]

    def find(self, code: str) -> MetricSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricSnapshot) -> None:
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

    def list(self) -> list[MetricSnapshot]:
        out: list[MetricSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_snapshot_store() -> MetricSnapshotStore:
    return MemoryMetricSnapshotStore(items={}, order=[])


@dataclass
class CachedMetricSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricSnapshotStore
    entries: dict[str, MetricSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricSnapshot]:
        return self.inner.list()


def new_cached_metric_snapshot_store(
    inner: MemoryMetricSnapshotStore,
    ttl: int,
    clock: Clock,
) -> MetricSnapshotStore:
    return CachedMetricSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricSnapshotQuery:
    """Selects metric snapshots. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricSnapshot]) -> list[MetricSnapshot]:
        matched: list[MetricSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_snapshots(store: MetricSnapshotStore, query: MetricSnapshotQuery) -> list[MetricSnapshot]:
    return query.apply(store.list())


class MetricSnapshotStep(Protocol):
    """One step of the metric snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricSnapshot, value: float) -> float: ...


@dataclass
class MinimumMetricSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapMetricSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricSnapshotExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: MetricSnapshot, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MetricSnapshotEngine:
    """Runs the metric snapshot steps in order and keeps a trace of each."""

    steps: list[MetricSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MetricSnapshot) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_metric_snapshot_engine() -> MetricSnapshotEngine:
    return MetricSnapshotEngine(
        steps=[MinimumMetricSnapshotAdjuster(minimum=13.6), CapMetricSnapshotAdjuster(cap=47798.0), MetricSnapshotExpiresAtOffsetAdjuster(weight=1.89)],
        trace=[],
        floor=0.4,
        ceiling=10665.8,
    )


@dataclass
class MetricSnapshotCoordinator:
    """Moves metric snapshots through their life cycle and keeps a journal of what it did."""

    store: MetricSnapshotStore
    validator: MetricSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: MetricSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric snapshot {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_snapshot_coordinator(store: MetricSnapshotStore, clock: Clock) -> MetricSnapshotCoordinator:
    return MetricSnapshotCoordinator(
        store=store,
        validator=default_metric_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_snapshot_engine(),
    )


def probe_metric_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_metric_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_guardrail_notices_for_snapshot(items: list[GuardrailNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_metric_snapshots_from_notice(items: list[GuardrailNotice]) -> list[MetricSnapshot]:
    out: list[MetricSnapshot] = []
    for item in items:
        derived = new_metric_snapshot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_metric_snapshot(item: MetricSnapshot) -> str:
    return guardrail_claim_bucket(item.projected_exposure())
