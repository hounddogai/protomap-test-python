"""Manual training run manifests: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.adjustment.training_run_bundle import (
    TrainingRunBundle,
    training_run_bundle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualTrainingRunManifestStatus(StrEnum):
    """Where a manual training run manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualTrainingRunManifest:
    """A manual training run manifest as the training run team keeps it."""

    code: str
    title: str
    ceiling: float
    currency: str
    weight: float
    updated_at: int
    status: ManualTrainingRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTrainingRunManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualTrainingRunManifestStatus) -> bool:
        match self.status:
            case ManualTrainingRunManifestStatus.PROPOSED:
                match next_:
                    case ManualTrainingRunManifestStatus.REJECTED | ManualTrainingRunManifestStatus.WITHDRAWN:
                        return True
                return False
            case ManualTrainingRunManifestStatus.APPROVED:
                return next_ == ManualTrainingRunManifestStatus.REJECTED
            case ManualTrainingRunManifestStatus.REJECTED:
                return next_ == ManualTrainingRunManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualTrainingRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual training run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.updated_at) - self.weight, 2)

    def copy(self) -> ManualTrainingRunManifest:
        return ManualTrainingRunManifest(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            currency=self.currency,
            weight=self.weight,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_training_run_manifest(code: str, title: str) -> ManualTrainingRunManifest:
    """Starts a manual training run manifest in status proposed."""
    return ManualTrainingRunManifest(
        code=code,
        title=title,
        ceiling=0.0,
        currency="",
        weight=0.0,
        updated_at=0,
        status=ManualTrainingRunManifestStatus.PROPOSED,
    )


class ManualTrainingRunManifestRule(Protocol):
    """A rule a manual training run manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualTrainingRunManifest) -> list[str]: ...


@dataclass
class ManualTrainingRunManifestRequiredCodeRule:
    message: str

    def check(self, item: ManualTrainingRunManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTrainingRunManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualTrainingRunManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class ManualTrainingRunManifestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualTrainingRunManifest) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTrainingRunManifestRequiredCurrencyRule:
    message: str

    def check(self, item: ManualTrainingRunManifest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTrainingRunManifestCodePrefixRule:
    prefix: str

    def check(self, item: ManualTrainingRunManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualTrainingRunManifestValidator:
    """Runs every rule of a manual training run manifest."""

    rules: list[ManualTrainingRunManifestRule]

    def validate(self, item: ManualTrainingRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualTrainingRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTrainingRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_training_run_manifest_validator() -> ManualTrainingRunManifestValidator:
    return ManualTrainingRunManifestValidator(
        rules=[ManualTrainingRunManifestRequiredCodeRule(message="manual training run manifest needs this field"), ManualTrainingRunManifestAllowedCodeRule(allowed=["rolling", "fallback", "weighted"]), ManualTrainingRunManifestCeilingRangeRule(min=1.2, max=3780.2), ManualTrainingRunManifestRequiredCurrencyRule(message="manual training run manifest needs a value"), ManualTrainingRunManifestCodePrefixRule(prefix="REF")],
    )


class ManualTrainingRunManifestStore(Protocol):
    """Keeps manual training run manifests by code."""

    def find(self, code: str) -> ManualTrainingRunManifest | None: ...

    def save(self, item: ManualTrainingRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTrainingRunManifest]: ...


@dataclass
class MemoryManualTrainingRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTrainingRunManifest]
    order: list[str]

    def find(self, code: str) -> ManualTrainingRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTrainingRunManifest) -> None:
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

    def list(self) -> list[ManualTrainingRunManifest]:
        out: list[ManualTrainingRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_training_run_manifest_store() -> ManualTrainingRunManifestStore:
    return MemoryManualTrainingRunManifestStore(items={}, order=[])


@dataclass
class CachedManualTrainingRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTrainingRunManifestStore
    entries: dict[str, ManualTrainingRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTrainingRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTrainingRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTrainingRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTrainingRunManifest]:
        return self.inner.list()


def new_cached_manual_training_run_manifest_store(
    inner: MemoryManualTrainingRunManifestStore,
    ttl: int,
    clock: Clock,
) -> ManualTrainingRunManifestStore:
    return CachedManualTrainingRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTrainingRunManifestQuery:
    """Selects manual training run manifests. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTrainingRunManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTrainingRunManifest]) -> list[ManualTrainingRunManifest]:
        matched: list[ManualTrainingRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_training_run_manifests(
    store: ManualTrainingRunManifestStore,
    query: ManualTrainingRunManifestQuery,
) -> list[ManualTrainingRunManifest]:
    return query.apply(store.list())


class ManualTrainingRunManifestFactor(Protocol):
    """One step of the manual training run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTrainingRunManifest, value: float) -> float: ...


@dataclass
class TieredManualTrainingRunManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualTrainingRunManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualTrainingRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualTrainingRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualTrainingRunManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualTrainingRunManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualTrainingRunManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualTrainingRunManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualTrainingRunManifestEngine:
    """Runs the manual training run manifest steps in order and keeps a trace of each."""

    steps: list[ManualTrainingRunManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualTrainingRunManifest) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualTrainingRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_training_run_manifest_engine(flags: Registry) -> ManualTrainingRunManifestEngine:
    return ManualTrainingRunManifestEngine(
        steps=[TieredManualTrainingRunManifestAdjuster(bounds=[9056.0, 9828.0], rates=[0.92, 1.01]), CapManualTrainingRunManifestAdjuster(cap=33253.0), MinimumManualTrainingRunManifestAdjuster(minimum=8.0), FlaggedManualTrainingRunManifestAdjuster(flags=flags, flag="manual-training-run-manifest-default", percent=5.9)],
        trace=[],
        floor=0.4,
        ceiling=81476.4,
    )


@dataclass
class ManualTrainingRunManifestReport:
    """Totals of manual training run manifests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_training_run_manifest_report(
    title: str,
    items: list[ManualTrainingRunManifest],
    clock: Clock,
) -> ManualTrainingRunManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualTrainingRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualTrainingRunManifestWorkflow:
    """Moves manual training run manifests through their life cycle and keeps a journal of what it did."""

    store: ManualTrainingRunManifestStore
    validator: ManualTrainingRunManifestValidator
    clock: Clock
    journal: list[str]
    engine: ManualTrainingRunManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual training run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTrainingRunManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual training run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTrainingRunManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual training run manifest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_manual_training_run_manifest_workflow(
    store: ManualTrainingRunManifestStore,
    clock: Clock,
    flags: Registry,
) -> ManualTrainingRunManifestWorkflow:
    return ManualTrainingRunManifestWorkflow(
        store=store,
        validator=default_manual_training_run_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_training_run_manifest_engine(flags),
    )


def manual_training_run_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69037.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69037.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_training_run_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_training_run_bundles_for_manifest(items: list[TrainingRunBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_manual_training_run_manifests_from_bundle(
    items: list[TrainingRunBundle],
) -> list[ManualTrainingRunManifest]:
    out: list[ManualTrainingRunManifest] = []
    for item in items:
        derived = new_manual_training_run_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_manual_training_run_manifest(item: ManualTrainingRunManifest) -> float:
    return training_run_bundle_weight(3, True)
