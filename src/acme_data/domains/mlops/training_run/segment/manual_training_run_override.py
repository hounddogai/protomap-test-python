"""Manual training run overrides: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.tier.feature_view_manifest import FeatureViewManifest
from acme_data.domains.mlops.feature_view.tier.feature_view_tier import feature_view_tier_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualTrainingRunOverrideStatus(StrEnum):
    """Where a manual training run override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualTrainingRunOverride:
    """A manual training run override as the training run team keeps it."""

    code: str
    name: str
    batch_size: int
    quantity: int
    amount: float
    dataset_id: str
    threshold: float
    schema_version: int
    maximum: float
    status: ManualTrainingRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTrainingRunOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualTrainingRunOverrideStatus) -> bool:
        match self.status:
            case ManualTrainingRunOverrideStatus.CREATED:
                return next_ == ManualTrainingRunOverrideStatus.VALIDATED
            case ManualTrainingRunOverrideStatus.VALIDATED:
                match next_:
                    case ManualTrainingRunOverrideStatus.PUBLISHED | ManualTrainingRunOverrideStatus.RETIRED:
                        return True
                return False
            case ManualTrainingRunOverrideStatus.PUBLISHED:
                return next_ == ManualTrainingRunOverrideStatus.RETIRED
        return False

    def move_to(self, next_: ManualTrainingRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual training run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.maximum - float(self.quantity), 2)

    def copy(self) -> ManualTrainingRunOverride:
        return ManualTrainingRunOverride(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            quantity=self.quantity,
            amount=self.amount,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            schema_version=self.schema_version,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_training_run_override(code: str, name: str) -> ManualTrainingRunOverride:
    """Starts a manual training run override in status created."""
    return ManualTrainingRunOverride(
        code=code,
        name=name,
        batch_size=0,
        quantity=0,
        amount=0.0,
        dataset_id="",
        threshold=0.0,
        schema_version=0,
        maximum=0.0,
        status=ManualTrainingRunOverrideStatus.CREATED,
    )


class ManualTrainingRunOverrideRule(Protocol):
    """A rule a manual training run override must pass. Check returns its problems, or none."""

    def check(self, item: ManualTrainingRunOverride) -> list[str]: ...


@dataclass
class ManualTrainingRunOverrideDatasetIdLengthRule:
    max_length: int

    def check(self, item: ManualTrainingRunOverride) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTrainingRunOverrideBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ManualTrainingRunOverride) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ManualTrainingRunOverrideThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ManualTrainingRunOverride) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTrainingRunOverrideValidator:
    """Runs every rule of a manual training run override."""

    rules: list[ManualTrainingRunOverrideRule]

    def validate(self, item: ManualTrainingRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualTrainingRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTrainingRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_training_run_override_validator() -> ManualTrainingRunOverrideValidator:
    return ManualTrainingRunOverrideValidator(
        rules=[ManualTrainingRunOverrideDatasetIdLengthRule(max_length=80), ManualTrainingRunOverrideBatchSizeRangeRule(min=32, max=255), ManualTrainingRunOverrideThresholdRangeRule(min=9.1, max=1212.3)],
    )


class ManualTrainingRunOverrideStore(Protocol):
    """Keeps manual training run overrides by code."""

    def find(self, code: str) -> ManualTrainingRunOverride | None: ...

    def save(self, item: ManualTrainingRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTrainingRunOverride]: ...


@dataclass
class MemoryManualTrainingRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTrainingRunOverride]
    order: list[str]

    def find(self, code: str) -> ManualTrainingRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTrainingRunOverride) -> None:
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

    def list(self) -> list[ManualTrainingRunOverride]:
        out: list[ManualTrainingRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_training_run_override_store() -> ManualTrainingRunOverrideStore:
    return MemoryManualTrainingRunOverrideStore(items={}, order=[])


@dataclass
class CachedManualTrainingRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTrainingRunOverrideStore
    entries: dict[str, ManualTrainingRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTrainingRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTrainingRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTrainingRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTrainingRunOverride]:
        return self.inner.list()


def new_cached_manual_training_run_override_store(
    inner: MemoryManualTrainingRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualTrainingRunOverrideStore:
    return CachedManualTrainingRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTrainingRunOverrideQuery:
    """Selects manual training run overrides. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTrainingRunOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTrainingRunOverride]) -> list[ManualTrainingRunOverride]:
        matched: list[ManualTrainingRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_training_run_overrides(
    store: ManualTrainingRunOverrideStore,
    query: ManualTrainingRunOverrideQuery,
) -> list[ManualTrainingRunOverride]:
    return query.apply(store.list())


class ManualTrainingRunOverrideAdjuster(Protocol):
    """One step of the manual training run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTrainingRunOverride, value: float) -> float: ...


@dataclass
class NameManualTrainingRunOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualTrainingRunOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualTrainingRunOverrideBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ManualTrainingRunOverride, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FlaggedManualTrainingRunOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualTrainingRunOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualTrainingRunOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualTrainingRunOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualTrainingRunOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualTrainingRunOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualTrainingRunOverrideEngine:
    """Runs the manual training run override steps in order and keeps a trace of each."""

    steps: list[ManualTrainingRunOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualTrainingRunOverride) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualTrainingRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_training_run_override_engine(flags: Registry) -> ManualTrainingRunOverrideEngine:
    return ManualTrainingRunOverrideEngine(
        steps=[NameManualTrainingRunOverrideAdjuster(factors={"south": 1.22}), ManualTrainingRunOverrideBatchSizeOffsetAdjuster(weight=1.42), FlaggedManualTrainingRunOverrideAdjuster(flags=flags, flag="manual-training-run-override-batched", percent=-4.5), RoundingManualTrainingRunOverrideAdjuster(step=0.5), PercentManualTrainingRunOverrideAdjuster(percent=-16.6)],
        trace=[],
        floor=1.0,
        ceiling=35512.5,
    )


def manual_training_run_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6246.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6246.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_training_run_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_feature_view_manifests_for_override(items: list[FeatureViewManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_manual_training_run_overrides_from_manifest(
    items: list[FeatureViewManifest],
) -> list[ManualTrainingRunOverride]:
    out: list[ManualTrainingRunOverride] = []
    for item in items:
        derived = new_manual_training_run_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_manual_training_run_override(item: ManualTrainingRunOverride) -> str:
    return feature_view_tier_bucket(item.net_total())
