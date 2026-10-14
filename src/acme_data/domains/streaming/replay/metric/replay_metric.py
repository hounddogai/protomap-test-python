"""Replay metrics: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.baseline.batched_schema_estimate import batched_schema_estimate_weight
from acme_data.domains.streaming.schema.baseline.schema_summary import SchemaSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ReplayMetricStatus(StrEnum):
    """Where a replay metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ReplayMetric:
    """A replay metric as the replay team keeps it."""

    code: str
    label: str
    region: str
    discount: float
    category: str
    contact_email: str
    currency: str
    updated_at: int
    status: ReplayMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ReplayMetricStatus) -> bool:
        match self.status:
            case ReplayMetricStatus.IDLE:
                match next_:
                    case ReplayMetricStatus.READY | ReplayMetricStatus.STOPPED:
                        return True
                return False
            case ReplayMetricStatus.WARMING:
                return next_ == ReplayMetricStatus.READY
            case ReplayMetricStatus.READY:
                match next_:
                    case ReplayMetricStatus.DRAINING | ReplayMetricStatus.STOPPED:
                        return True
                return False
            case ReplayMetricStatus.DRAINING:
                match next_:
                    case ReplayMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'replay metric'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.discount * float(self.updated_at), 2)

    def copy(self) -> ReplayMetric:
        return ReplayMetric(
            code=self.code,
            label=self.label,
            region=self.region,
            discount=self.discount,
            category=self.category,
            contact_email=self.contact_email,
            currency=self.currency,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_replay_metric(code: str, label: str) -> ReplayMetric:
    """Starts a replay metric in status idle."""
    return ReplayMetric(
        code=code,
        label=label,
        region="",
        discount=0.0,
        category="",
        contact_email="",
        currency="",
        updated_at=0,
        status=ReplayMetricStatus.IDLE,
    )


class ReplayMetricRule(Protocol):
    """A rule a replay metric must pass. Check returns its problems, or none."""

    def check(self, item: ReplayMetric) -> list[str]: ...


@dataclass
class ReplayMetricCodeLengthRule:
    max_length: int

    def check(self, item: ReplayMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMetricLabelLengthRule:
    max_length: int

    def check(self, item: ReplayMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMetricRegionLengthRule:
    max_length: int

    def check(self, item: ReplayMetric) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayMetricRequiredCodeRule:
    message: str

    def check(self, item: ReplayMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayMetricCodePrefixRule:
    prefix: str

    def check(self, item: ReplayMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayMetricValidator:
    """Runs every rule of a replay metric."""

    rules: list[ReplayMetricRule]

    def validate(self, item: ReplayMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_metric_validator() -> ReplayMetricValidator:
    return ReplayMetricValidator(
        rules=[ReplayMetricCodeLengthRule(max_length=32), ReplayMetricLabelLengthRule(max_length=255), ReplayMetricRegionLengthRule(max_length=32), ReplayMetricRequiredCodeRule(message="replay metric needs an entry"), ReplayMetricCodePrefixRule(prefix="REF")],
    )


class ReplayMetricStore(Protocol):
    """Keeps replay metrics by code."""

    def find(self, code: str) -> ReplayMetric | None: ...

    def save(self, item: ReplayMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayMetric]: ...


@dataclass
class MemoryReplayMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayMetric]
    order: list[str]

    def find(self, code: str) -> ReplayMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayMetric) -> None:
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

    def list(self) -> list[ReplayMetric]:
        out: list[ReplayMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_metric_store() -> ReplayMetricStore:
    return MemoryReplayMetricStore(items={}, order=[])


@dataclass
class CachedReplayMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayMetricStore
    entries: dict[str, ReplayMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayMetric]:
        return self.inner.list()


def new_cached_replay_metric_store(inner: MemoryReplayMetricStore, ttl: int, clock: Clock) -> ReplayMetricStore:
    return CachedReplayMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayMetricQuery:
    """Selects replay metrics. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayMetric]) -> list[ReplayMetric]:
        matched: list[ReplayMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_metrics(store: ReplayMetricStore, query: ReplayMetricQuery) -> list[ReplayMetric]:
    return query.apply(store.list())


class ReplayMetricStep(Protocol):
    """One step of the replay metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayMetric, value: float) -> float: ...


@dataclass
class PercentReplayMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedReplayMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredReplayMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ReplayMetricEngine:
    """Runs the replay metric steps in order and keeps a trace of each."""

    steps: list[ReplayMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayMetric) -> float:
        current = item.adjusted_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_metric_engine(flags: Registry) -> ReplayMetricEngine:
    return ReplayMetricEngine(
        steps=[PercentReplayMetricAdjuster(percent=18.5), FlaggedReplayMetricAdjuster(flags=flags, flag="replay-metric-regional", percent=-4.2), TieredReplayMetricAdjuster(bounds=[2196.0, 2515.0, 2971.0, 4596.0], rates=[0.84, 0.97, 1.06, 0.91])],
        trace=[],
        floor=2.8,
        ceiling=79416.2,
    )


@dataclass
class ReplayMetricDesk:
    """Moves replay metrics through their life cycle and keeps a journal of what it did."""

    store: ReplayMetricStore
    validator: ReplayMetricValidator
    clock: Clock
    journal: list[str]
    engine: ReplayMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay metric {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_replay_metric_desk(store: ReplayMetricStore, clock: Clock, flags: Registry) -> ReplayMetricDesk:
    return ReplayMetricDesk(
        store=store,
        validator=default_replay_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_metric_engine(flags),
    )


def classify_replay_metric(score: float) -> str:
    """Names the band a replay metric score falls in."""
    if score < 8.4:
        return "critical"
    if score < 11.6:
        return "minimal"
    if score < 11.8:
        return "ok"
    if score < 12.3:
        return "medium"
    return "low"


def replay_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_schema_summaries_for_metric(items: list[SchemaSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_replay_metrics_from_summary(items: list[SchemaSummary]) -> list[ReplayMetric]:
    out: list[ReplayMetric] = []
    for item in items:
        derived = new_replay_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_replay_metric(item: ReplayMetric) -> float:
    return batched_schema_estimate_weight(8, True)
