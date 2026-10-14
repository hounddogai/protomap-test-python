"""Tiered mapping metrics: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_quota.mapping_preference import MappingPreference
from acme_data.domains.ingestion.mapping.mapping_quota.primary_mapping_rollup import primary_mapping_rollup_weight
from acme_data.domains.ingestion.throttle.proposal.pending_throttle_proposal import PendingThrottleProposal
from acme_data.domains.ingestion.throttle.proposal.throttle_estimate import throttle_estimate_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredMappingMetricStatus(StrEnum):
    """Where a tiered mapping metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredMappingMetric:
    """The record of a tiered mapping metric and its current status."""

    code: str
    title: str
    name: str
    version: int
    rate: float
    owner_id: str
    phone: str
    currency: str
    partition: str
    status: TieredMappingMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMappingMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredMappingMetricStatus) -> bool:
        match self.status:
            case TieredMappingMetricStatus.NEW:
                match next_:
                    case TieredMappingMetricStatus.RUNNING | TieredMappingMetricStatus.DONE:
                        return True
                return False
            case TieredMappingMetricStatus.QUEUED:
                match next_:
                    case TieredMappingMetricStatus.RUNNING:
                        return True
                return False
            case TieredMappingMetricStatus.RUNNING:
                return next_ == TieredMappingMetricStatus.DONE or next_ == TieredMappingMetricStatus.FAILED
            case TieredMappingMetricStatus.DONE:
                return next_ == TieredMappingMetricStatus.FAILED
        return False

    def move_to(self, next_: TieredMappingMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered mapping metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.version) * self.rate, 2)

    def copy(self) -> TieredMappingMetric:
        return TieredMappingMetric(
            code=self.code,
            title=self.title,
            name=self.name,
            version=self.version,
            rate=self.rate,
            owner_id=self.owner_id,
            phone=self.phone,
            currency=self.currency,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_mapping_metric(code: str, title: str) -> TieredMappingMetric:
    """Starts a tiered mapping metric in status new."""
    return TieredMappingMetric(
        code=code,
        title=title,
        name="",
        version=0,
        rate=0.0,
        owner_id="",
        phone="",
        currency="",
        partition="",
        status=TieredMappingMetricStatus.NEW,
    )


class TieredMappingMetricRule(Protocol):
    """A rule a tiered mapping metric must pass. Check returns its problems, or none."""

    def check(self, item: TieredMappingMetric) -> list[str]: ...


@dataclass
class TieredMappingMetricTitleLengthRule:
    max_length: int

    def check(self, item: TieredMappingMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingMetricRequiredOwnerIdRule:
    message: str

    def check(self, item: TieredMappingMetric) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMappingMetricVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredMappingMetric) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMappingMetricValidator:
    """Runs every rule of a tiered mapping metric."""

    rules: list[TieredMappingMetricRule]

    def validate(self, item: TieredMappingMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredMappingMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMappingMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_mapping_metric_validator() -> TieredMappingMetricValidator:
    return TieredMappingMetricValidator(
        rules=[TieredMappingMetricTitleLengthRule(max_length=255), TieredMappingMetricRequiredOwnerIdRule(message="tiered mapping metric needs an entry"), TieredMappingMetricVersionRangeRule(min=64, max=3600)],
    )


class TieredMappingMetricStore(Protocol):
    """Keeps tiered mapping metrics by code."""

    def find(self, code: str) -> TieredMappingMetric | None: ...

    def save(self, item: TieredMappingMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMappingMetric]: ...


@dataclass
class MemoryTieredMappingMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMappingMetric]
    order: list[str]

    def find(self, code: str) -> TieredMappingMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMappingMetric) -> None:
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

    def list(self) -> list[TieredMappingMetric]:
        out: list[TieredMappingMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_mapping_metric_store() -> TieredMappingMetricStore:
    return MemoryTieredMappingMetricStore(items={}, order=[])


@dataclass
class CachedTieredMappingMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMappingMetricStore
    entries: dict[str, TieredMappingMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMappingMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMappingMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMappingMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMappingMetric]:
        return self.inner.list()


def new_cached_tiered_mapping_metric_store(
    inner: MemoryTieredMappingMetricStore,
    ttl: int,
    clock: Clock,
) -> TieredMappingMetricStore:
    return CachedTieredMappingMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMappingMetricQuery:
    """Selects tiered mapping metrics. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMappingMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMappingMetric]) -> list[TieredMappingMetric]:
        matched: list[TieredMappingMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_mapping_metrics(
    store: TieredMappingMetricStore,
    query: TieredMappingMetricQuery,
) -> list[TieredMappingMetric]:
    return query.apply(store.list())


class TieredMappingMetricFactor(Protocol):
    """One step of the tiered mapping metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMappingMetric, value: float) -> float: ...


@dataclass
class PercentTieredMappingMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMappingMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredMappingMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMappingMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredMappingMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredMappingMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleTieredMappingMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredMappingMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMappingMetricEngine:
    """Runs the tiered mapping metric steps in order and keeps a trace of each."""

    steps: list[TieredMappingMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredMappingMetric) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredMappingMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_mapping_metric_engine(flags: Registry) -> TieredMappingMetricEngine:
    return TieredMappingMetricEngine(
        steps=[PercentTieredMappingMetricAdjuster(percent=-24.7), RoundingTieredMappingMetricAdjuster(step=5.0), FlaggedTieredMappingMetricAdjuster(flags=flags, flag="tiered-mapping-metric-legacy", percent=5.5), TitleTieredMappingMetricAdjuster(factors={"retail": 0.87})],
        trace=[],
        floor=2.9,
        ceiling=88280.9,
    )


def probe_tiered_mapping_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-mapping-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_mapping_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_mapping_preferences_for_metric(items: list[MappingPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_tiered_mapping_metrics_from_preference(items: list[MappingPreference]) -> list[TieredMappingMetric]:
    out: list[TieredMappingMetric] = []
    for item in items:
        derived = new_tiered_mapping_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_tiered_mapping_metric(item: TieredMappingMetric) -> float:
    return primary_mapping_rollup_weight(9, True)


def summarize_pending_throttle_proposals_for_metric(items: list[PendingThrottleProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_tiered_mapping_metrics_from_proposal(items: list[PendingThrottleProposal]) -> list[TieredMappingMetric]:
    out: list[TieredMappingMetric] = []
    for item in items:
        derived = new_tiered_mapping_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_tiered_mapping_metric(item: TieredMappingMetric) -> str:
    return throttle_estimate_bucket(item.weighted_volume())
