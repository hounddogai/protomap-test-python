"""Training run bundles: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_quota.default_feature_view_quota import DefaultFeatureViewQuota
from acme_data.domains.mlops.feature_view.view_quota.feature_view_plan import feature_view_plan_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TrainingRunBundleStatus(StrEnum):
    """Where a training run bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TrainingRunBundle:
    """A training run bundle as the training run team keeps it."""

    code: str
    name: str
    freshness_hours: int
    checksum: str
    batch_size: int
    status: TrainingRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunBundleStatus) -> bool:
        match self.status:
            case TrainingRunBundleStatus.REQUESTED:
                return next_ == TrainingRunBundleStatus.GRANTED
            case TrainingRunBundleStatus.GRANTED:
                match next_:
                    case TrainingRunBundleStatus.EXPIRED:
                        return True
                return False
            case TrainingRunBundleStatus.REVOKED:
                match next_:
                    case TrainingRunBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) - float(self.freshness_hours), 2)

    def copy(self) -> TrainingRunBundle:
        return TrainingRunBundle(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_bundle(code: str, name: str) -> TrainingRunBundle:
    """Starts a training run bundle in status requested."""
    return TrainingRunBundle(
        code=code,
        name=name,
        freshness_hours=0,
        checksum="",
        batch_size=0,
        status=TrainingRunBundleStatus.REQUESTED,
    )


class TrainingRunBundleRule(Protocol):
    """A rule a training run bundle must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunBundle) -> list[str]: ...


@dataclass
class TrainingRunBundleRequiredChecksumRule:
    message: str

    def check(self, item: TrainingRunBundle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunBundleCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunBundleCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunBundleValidator:
    """Runs every rule of a training run bundle."""

    rules: list[TrainingRunBundleRule]

    def validate(self, item: TrainingRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_bundle_validator() -> TrainingRunBundleValidator:
    return TrainingRunBundleValidator(
        rules=[TrainingRunBundleRequiredChecksumRule(message="training run bundle needs this field"), TrainingRunBundleCodePrefixRule(prefix="Q"), TrainingRunBundleCodeLengthRule(max_length=64)],
    )


class TrainingRunBundleStore(Protocol):
    """Keeps training run bundles by code."""

    def find(self, code: str) -> TrainingRunBundle | None: ...

    def save(self, item: TrainingRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunBundle]: ...


@dataclass
class MemoryTrainingRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunBundle]
    order: list[str]

    def find(self, code: str) -> TrainingRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunBundle) -> None:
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

    def list(self) -> list[TrainingRunBundle]:
        out: list[TrainingRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_bundle_store() -> TrainingRunBundleStore:
    return MemoryTrainingRunBundleStore(items={}, order=[])


@dataclass
class CachedTrainingRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunBundleStore
    entries: dict[str, TrainingRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunBundle]:
        return self.inner.list()


def new_cached_training_run_bundle_store(
    inner: MemoryTrainingRunBundleStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunBundleStore:
    return CachedTrainingRunBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunBundleQuery:
    """Selects training run bundles. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunBundle]) -> list[TrainingRunBundle]:
        matched: list[TrainingRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_bundles(
    store: TrainingRunBundleStore,
    query: TrainingRunBundleQuery,
) -> list[TrainingRunBundle]:
    return query.apply(store.list())


def probe_training_run_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_feature_view_quotas_for_bundle(items: list[DefaultFeatureViewQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_training_run_bundles_from_quota(items: list[DefaultFeatureViewQuota]) -> list[TrainingRunBundle]:
    out: list[TrainingRunBundle] = []
    for item in items:
        derived = new_training_run_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_training_run_bundle(item: TrainingRunBundle) -> str:
    return feature_view_plan_bucket(item.weighted_value())
