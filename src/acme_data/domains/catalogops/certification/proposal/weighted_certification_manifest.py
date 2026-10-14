"""Weighted certification manifests: the record, its validation rules, stores, calculation, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.baseline.pending_classification_variance import (
    PendingClassificationVariance,
)
from acme_data.domains.catalogops.classification.baseline.rolling_classification_baseline import (
    normalize_rolling_classification_baseline_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCertificationManifestStatus(StrEnum):
    """Where a weighted certification manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedCertificationManifest:
    """One weighted certification manifest, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    attempts: int
    schema_version: int
    unit: str
    status: WeightedCertificationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCertificationManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedCertificationManifestStatus) -> bool:
        match self.status:
            case WeightedCertificationManifestStatus.IDLE:
                match next_:
                    case WeightedCertificationManifestStatus.DRAINING | WeightedCertificationManifestStatus.STOPPED:
                        return True
                return False
            case WeightedCertificationManifestStatus.WARMING:
                return next_ == WeightedCertificationManifestStatus.DRAINING
            case WeightedCertificationManifestStatus.READY:
                return next_ == WeightedCertificationManifestStatus.DRAINING
            case WeightedCertificationManifestStatus.DRAINING:
                match next_:
                    case WeightedCertificationManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCertificationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted certification manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.attempts) + float(self.schema_version), 2)

    def copy(self) -> WeightedCertificationManifest:
        return WeightedCertificationManifest(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            attempts=self.attempts,
            schema_version=self.schema_version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_certification_manifest(code: str, name: str) -> WeightedCertificationManifest:
    """Starts a weighted certification manifest in status idle."""
    return WeightedCertificationManifest(
        code=code,
        name=name,
        attributes={},
        attempts=0,
        schema_version=0,
        unit="",
        status=WeightedCertificationManifestStatus.IDLE,
    )


class WeightedCertificationManifestRule(Protocol):
    """A rule a weighted certification manifest must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCertificationManifest) -> list[str]: ...


@dataclass
class WeightedCertificationManifestCodePrefixRule:
    prefix: str

    def check(self, item: WeightedCertificationManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedCertificationManifestAllowedUnitRule:
    allowed: list[str]

    def check(self, item: WeightedCertificationManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is below minimum"]
        return []


@dataclass
class WeightedCertificationManifestRequiredCodeRule:
    message: str

    def check(self, item: WeightedCertificationManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationManifestRequiredNameRule:
    message: str

    def check(self, item: WeightedCertificationManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationManifestUnitLengthRule:
    max_length: int

    def check(self, item: WeightedCertificationManifest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCertificationManifestRequiredUnitRule:
    message: str

    def check(self, item: WeightedCertificationManifest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationManifestValidator:
    """Runs every rule of a weighted certification manifest."""

    rules: list[WeightedCertificationManifestRule]

    def validate(self, item: WeightedCertificationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCertificationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCertificationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_certification_manifest_validator() -> WeightedCertificationManifestValidator:
    return WeightedCertificationManifestValidator(
        rules=[WeightedCertificationManifestCodePrefixRule(prefix="X"), WeightedCertificationManifestAllowedUnitRule(allowed=["lenient", "fallback"]), WeightedCertificationManifestRequiredCodeRule(message="weighted certification manifest needs this field"), WeightedCertificationManifestRequiredNameRule(message="weighted certification manifest needs this field"), WeightedCertificationManifestUnitLengthRule(max_length=255), WeightedCertificationManifestRequiredUnitRule(message="weighted certification manifest needs a value")],
    )


class WeightedCertificationManifestStore(Protocol):
    """Keeps weighted certification manifests by code."""

    def find(self, code: str) -> WeightedCertificationManifest | None: ...

    def save(self, item: WeightedCertificationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCertificationManifest]: ...


@dataclass
class MemoryWeightedCertificationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCertificationManifest]
    order: list[str]

    def find(self, code: str) -> WeightedCertificationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCertificationManifest) -> None:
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

    def list(self) -> list[WeightedCertificationManifest]:
        out: list[WeightedCertificationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_certification_manifest_store() -> WeightedCertificationManifestStore:
    return MemoryWeightedCertificationManifestStore(items={}, order=[])


@dataclass
class CachedWeightedCertificationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCertificationManifestStore
    entries: dict[str, WeightedCertificationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCertificationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCertificationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCertificationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCertificationManifest]:
        return self.inner.list()


def new_cached_weighted_certification_manifest_store(
    inner: MemoryWeightedCertificationManifestStore,
    ttl: int,
    clock: Clock,
) -> WeightedCertificationManifestStore:
    return CachedWeightedCertificationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCertificationManifestQuery:
    """Selects weighted certification manifests. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCertificationManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCertificationManifest]) -> list[WeightedCertificationManifest]:
        matched: list[WeightedCertificationManifest] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_certification_manifests(
    store: WeightedCertificationManifestStore,
    query: WeightedCertificationManifestQuery,
) -> list[WeightedCertificationManifest]:
    return query.apply(store.list())


class WeightedCertificationManifestStep(Protocol):
    """One step of the weighted certification manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCertificationManifest, value: float) -> float: ...


@dataclass
class MinimumWeightedCertificationManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedCertificationManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedCertificationManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCertificationManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedCertificationManifestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: WeightedCertificationManifest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PercentWeightedCertificationManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCertificationManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedCertificationManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCertificationManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedCertificationManifestEngine:
    """Runs the weighted certification manifest steps in order and keeps a trace of each."""

    steps: list[WeightedCertificationManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedCertificationManifest) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[WeightedCertificationManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_certification_manifest_engine() -> WeightedCertificationManifestEngine:
    return WeightedCertificationManifestEngine(
        steps=[MinimumWeightedCertificationManifestAdjuster(minimum=15.0), TieredWeightedCertificationManifestAdjuster(bounds=[1890.0, 5688.0, 9780.0], rates=[0.87, 1.12, 1.08]), WeightedCertificationManifestAttemptsOffsetAdjuster(weight=1.32), PercentWeightedCertificationManifestAdjuster(percent=18.4), RoundingWeightedCertificationManifestAdjuster(step=0.5)],
        trace=[],
        floor=1.3,
        ceiling=34528.0,
    )


@dataclass
class WeightedCertificationManifestReport:
    """Totals of weighted certification manifests by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_weighted_certification_manifest_report(
    title: str,
    items: list[WeightedCertificationManifest],
    clock: Clock,
) -> WeightedCertificationManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCertificationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_certification_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-certification-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_certification_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5285.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5285.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_certification_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_pending_classification_variances_for_manifest(
    items: list[PendingClassificationVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_weighted_certification_manifests_from_variance(
    items: list[PendingClassificationVariance],
) -> list[WeightedCertificationManifest]:
    out: list[WeightedCertificationManifest] = []
    for item in items:
        derived = new_weighted_certification_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_weighted_certification_manifest(item: WeightedCertificationManifest) -> str:
    return normalize_rolling_classification_baseline_code(item.code)
