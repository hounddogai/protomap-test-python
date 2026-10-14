"""Global metric quotas: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.override_item.legacy_experiment_metric import (
    LegacyExperimentMetric,
    legacy_experiment_metric_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalMetricQuotaStatus(StrEnum):
    """Where a global metric quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalMetricQuota:
    """A global metric quota as the metric team keeps it."""

    code: str
    label: str
    job_id: str
    owner_id: str
    revision: int
    starts_at: int
    region: str
    pinned: bool
    feature_name: str
    updated_at: int
    status: GlobalMetricQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMetricQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalMetricQuotaStatus) -> bool:
        match self.status:
            case GlobalMetricQuotaStatus.REQUESTED:
                return next_ == GlobalMetricQuotaStatus.REVOKED or next_ == GlobalMetricQuotaStatus.EXPIRED
            case GlobalMetricQuotaStatus.GRANTED:
                match next_:
                    case GlobalMetricQuotaStatus.EXPIRED:
                        return True
                return False
            case GlobalMetricQuotaStatus.REVOKED:
                return next_ == GlobalMetricQuotaStatus.EXPIRED
        return False

    def move_to(self, next_: GlobalMetricQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global metric quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.revision) - float(self.updated_at), 2)

    def copy(self) -> GlobalMetricQuota:
        return GlobalMetricQuota(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            owner_id=self.owner_id,
            revision=self.revision,
            starts_at=self.starts_at,
            region=self.region,
            pinned=self.pinned,
            feature_name=self.feature_name,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_metric_quota(code: str, label: str) -> GlobalMetricQuota:
    """Starts a global metric quota in status requested."""
    return GlobalMetricQuota(
        code=code,
        label=label,
        job_id="",
        owner_id="",
        revision=0,
        starts_at=0,
        region="",
        pinned=False,
        feature_name="",
        updated_at=0,
        status=GlobalMetricQuotaStatus.REQUESTED,
    )


class GlobalMetricQuotaRule(Protocol):
    """A rule a global metric quota must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMetricQuota) -> list[str]: ...


@dataclass
class GlobalMetricQuotaLabelLengthRule:
    max_length: int

    def check(self, item: GlobalMetricQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMetricQuotaRequiredCodeRule:
    message: str

    def check(self, item: GlobalMetricQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMetricQuotaRequiredJobIdRule:
    message: str

    def check(self, item: GlobalMetricQuota) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMetricQuotaValidator:
    """Runs every rule of a global metric quota."""

    rules: list[GlobalMetricQuotaRule]

    def validate(self, item: GlobalMetricQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMetricQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMetricQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_metric_quota_validator() -> GlobalMetricQuotaValidator:
    return GlobalMetricQuotaValidator(
        rules=[GlobalMetricQuotaLabelLengthRule(max_length=64), GlobalMetricQuotaRequiredCodeRule(message="global metric quota needs a value"), GlobalMetricQuotaRequiredJobIdRule(message="global metric quota needs a value")],
    )


class GlobalMetricQuotaStore(Protocol):
    """Keeps global metric quotas by code."""

    def find(self, code: str) -> GlobalMetricQuota | None: ...

    def save(self, item: GlobalMetricQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMetricQuota]: ...


@dataclass
class MemoryGlobalMetricQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMetricQuota]
    order: list[str]

    def find(self, code: str) -> GlobalMetricQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMetricQuota) -> None:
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

    def list(self) -> list[GlobalMetricQuota]:
        out: list[GlobalMetricQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_metric_quota_store() -> GlobalMetricQuotaStore:
    return MemoryGlobalMetricQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalMetricQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMetricQuotaStore
    entries: dict[str, GlobalMetricQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMetricQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMetricQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMetricQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMetricQuota]:
        return self.inner.list()


def new_cached_global_metric_quota_store(
    inner: MemoryGlobalMetricQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalMetricQuotaStore:
    return CachedGlobalMetricQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalMetricQuotaQuery:
    """Selects global metric quotas. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMetricQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMetricQuota]) -> list[GlobalMetricQuota]:
        matched: list[GlobalMetricQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_metric_quotas(
    store: GlobalMetricQuotaStore,
    query: GlobalMetricQuotaQuery,
) -> list[GlobalMetricQuota]:
    return query.apply(store.list())


class GlobalMetricQuotaAdjuster(Protocol):
    """One step of the global metric quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMetricQuota, value: float) -> float: ...


@dataclass
class PercentGlobalMetricQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalMetricQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalMetricQuotaUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: GlobalMetricQuota, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapGlobalMetricQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMetricQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalMetricQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalMetricQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalMetricQuotaEngine:
    """Runs the global metric quota steps in order and keeps a trace of each."""

    steps: list[GlobalMetricQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalMetricQuota) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[GlobalMetricQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_metric_quota_engine() -> GlobalMetricQuotaEngine:
    return GlobalMetricQuotaEngine(
        steps=[PercentGlobalMetricQuotaAdjuster(percent=13.6), GlobalMetricQuotaUpdatedAtOffsetAdjuster(weight=1.61), CapGlobalMetricQuotaAdjuster(cap=3760.0), TieredGlobalMetricQuotaAdjuster(bounds=[5906.0, 8993.0, 9831.0], rates=[1.12, 1.04, 1.12])],
        trace=[],
        floor=4.6,
        ceiling=89020.8,
    )


@dataclass
class GlobalMetricQuotaCoordinator:
    """Moves global metric quotas through their life cycle and keeps a journal of what it did."""

    store: GlobalMetricQuotaStore
    validator: GlobalMetricQuotaValidator
    clock: Clock
    journal: list[str]
    engine: GlobalMetricQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global metric quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalMetricQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global metric quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalMetricQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global metric quota {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_metric_quota_coordinator(
    store: GlobalMetricQuotaStore,
    clock: Clock,
) -> GlobalMetricQuotaCoordinator:
    return GlobalMetricQuotaCoordinator(
        store=store,
        validator=default_global_metric_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_global_metric_quota_engine(),
    )


def probe_global_metric_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-metric-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_metric_quota_code(code: str) -> str:
    """Puts a global metric quota code in its canonical GMQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GMQ-"):
        return clean
    return f"GMQ-{clean.replace(' ', '-')}"


def global_metric_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36320.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36320.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_metric_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_legacy_experiment_metrics_for_quota(items: list[LegacyExperimentMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_global_metric_quotas_from_metric(items: list[LegacyExperimentMetric]) -> list[GlobalMetricQuota]:
    out: list[GlobalMetricQuota] = []
    for item in items:
        derived = new_global_metric_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_global_metric_quota(item: GlobalMetricQuota) -> float:
    return legacy_experiment_metric_weight(8, True)
