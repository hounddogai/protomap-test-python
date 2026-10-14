"""Batched storage tier manifests: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.profile.adaptive_storage_tier_audit import (
    adaptive_storage_tier_audit_bucket,
)
from acme_data.domains.costops.storage_tier.profile.capped_storage_tier_variance import CappedStorageTierVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedStorageTierManifestStatus(StrEnum):
    """Where a batched storage tier manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedStorageTierManifest:
    """One batched storage tier manifest, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    unit: str
    weight: float
    starts_at: int
    sequence: int
    region: str
    status: BatchedStorageTierManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStorageTierManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedStorageTierManifestStatus) -> bool:
        match self.status:
            case BatchedStorageTierManifestStatus.CREATED:
                match next_:
                    case BatchedStorageTierManifestStatus.VALIDATED | BatchedStorageTierManifestStatus.PUBLISHED:
                        return True
                return False
            case BatchedStorageTierManifestStatus.VALIDATED:
                return next_ == BatchedStorageTierManifestStatus.PUBLISHED or next_ == BatchedStorageTierManifestStatus.RETIRED
            case BatchedStorageTierManifestStatus.PUBLISHED:
                return next_ == BatchedStorageTierManifestStatus.RETIRED
        return False

    def move_to(self, next_: BatchedStorageTierManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched storage tier manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.starts_at) * self.weight, 2)

    def copy(self) -> BatchedStorageTierManifest:
        return BatchedStorageTierManifest(
            code=self.code,
            label=self.label,
            phone=self.phone,
            unit=self.unit,
            weight=self.weight,
            starts_at=self.starts_at,
            sequence=self.sequence,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_storage_tier_manifest(code: str, label: str) -> BatchedStorageTierManifest:
    """Starts a batched storage tier manifest in status created."""
    return BatchedStorageTierManifest(
        code=code,
        label=label,
        phone="",
        unit="",
        weight=0.0,
        starts_at=0,
        sequence=0,
        region="",
        status=BatchedStorageTierManifestStatus.CREATED,
    )


class BatchedStorageTierManifestRule(Protocol):
    """A rule a batched storage tier manifest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStorageTierManifest) -> list[str]: ...


@dataclass
class BatchedStorageTierManifestWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedStorageTierManifest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class BatchedStorageTierManifestSequenceRangeRule:
    min: int
    max: int

    def check(self, item: BatchedStorageTierManifest) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedStorageTierManifestUnitLengthRule:
    max_length: int

    def check(self, item: BatchedStorageTierManifest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStorageTierManifestPhoneLengthRule:
    max_length: int

    def check(self, item: BatchedStorageTierManifest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedStorageTierManifestRequiredCodeRule:
    message: str

    def check(self, item: BatchedStorageTierManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedStorageTierManifestValidator:
    """Runs every rule of a batched storage tier manifest."""

    rules: list[BatchedStorageTierManifestRule]

    def validate(self, item: BatchedStorageTierManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStorageTierManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStorageTierManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_storage_tier_manifest_validator() -> BatchedStorageTierManifestValidator:
    return BatchedStorageTierManifestValidator(
        rules=[BatchedStorageTierManifestWeightRangeRule(min=7.4, max=3935.2), BatchedStorageTierManifestSequenceRangeRule(min=64, max=80), BatchedStorageTierManifestUnitLengthRule(max_length=32), BatchedStorageTierManifestPhoneLengthRule(max_length=255), BatchedStorageTierManifestRequiredCodeRule(message="batched storage tier manifest needs a value")],
    )


class BatchedStorageTierManifestStore(Protocol):
    """Keeps batched storage tier manifests by code."""

    def find(self, code: str) -> BatchedStorageTierManifest | None: ...

    def save(self, item: BatchedStorageTierManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStorageTierManifest]: ...


@dataclass
class MemoryBatchedStorageTierManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStorageTierManifest]
    order: list[str]

    def find(self, code: str) -> BatchedStorageTierManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStorageTierManifest) -> None:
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

    def list(self) -> list[BatchedStorageTierManifest]:
        out: list[BatchedStorageTierManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_storage_tier_manifest_store() -> BatchedStorageTierManifestStore:
    return MemoryBatchedStorageTierManifestStore(items={}, order=[])


@dataclass
class CachedBatchedStorageTierManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStorageTierManifestStore
    entries: dict[str, BatchedStorageTierManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStorageTierManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStorageTierManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStorageTierManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStorageTierManifest]:
        return self.inner.list()


def new_cached_batched_storage_tier_manifest_store(
    inner: MemoryBatchedStorageTierManifestStore,
    ttl: int,
    clock: Clock,
) -> BatchedStorageTierManifestStore:
    return CachedBatchedStorageTierManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStorageTierManifestQuery:
    """Selects batched storage tier manifests. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStorageTierManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStorageTierManifest]) -> list[BatchedStorageTierManifest]:
        matched: list[BatchedStorageTierManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_storage_tier_manifests(
    store: BatchedStorageTierManifestStore,
    query: BatchedStorageTierManifestQuery,
) -> list[BatchedStorageTierManifest]:
    return query.apply(store.list())


class BatchedStorageTierManifestStep(Protocol):
    """One step of the batched storage tier manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedStorageTierManifest, value: float) -> float: ...


@dataclass
class CapBatchedStorageTierManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedStorageTierManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedStorageTierManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedStorageTierManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedStorageTierManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedStorageTierManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedStorageTierManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedStorageTierManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedStorageTierManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedStorageTierManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedStorageTierManifestEngine:
    """Runs the batched storage tier manifest steps in order and keeps a trace of each."""

    steps: list[BatchedStorageTierManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedStorageTierManifest) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[BatchedStorageTierManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_storage_tier_manifest_engine() -> BatchedStorageTierManifestEngine:
    return BatchedStorageTierManifestEngine(
        steps=[CapBatchedStorageTierManifestAdjuster(cap=44065.0), TieredBatchedStorageTierManifestAdjuster(bounds=[2616.0, 5693.0, 6577.0, 7919.0], rates=[0.85, 1.18, 1.09, 0.94]), PercentBatchedStorageTierManifestAdjuster(percent=2.0), MinimumBatchedStorageTierManifestAdjuster(minimum=49.8), RoundingBatchedStorageTierManifestAdjuster(step=0.05)],
        trace=[],
        floor=4.1,
        ceiling=79727.3,
    )


@dataclass
class BatchedStorageTierManifestView:
    """How screens and exports show a batched storage tier manifest."""

    code_text: str
    label_text: str
    phone_text: str
    unit: str
    weight: str
    starts_at_text: str
    sequence: str
    region: str
    status_label: str


def to_batched_storage_tier_manifest_view(item: BatchedStorageTierManifest) -> BatchedStorageTierManifestView:
    return BatchedStorageTierManifestView(
        code_text=item.code,
        label_text=item.label,
        phone_text=item.phone,
        unit=item.unit,
        weight=format(item.weight, ".2f"),
        starts_at_text=str(item.starts_at),
        sequence=str(item.sequence),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_batched_storage_tier_manifest_views(
    items: list[BatchedStorageTierManifest],
) -> list[BatchedStorageTierManifestView]:
    views: list[BatchedStorageTierManifestView] = []
    for item in items:
        views.append(to_batched_storage_tier_manifest_view(item))
    return views


def sum_batched_storage_tier_manifest_view(view: BatchedStorageTierManifestView) -> float:
    parsed_weight = float(view.weight)
    parsed_starts_at = int(view.starts_at_text)
    parsed_sequence = int(view.sequence)
    return parsed_weight + float(parsed_starts_at) + float(parsed_sequence)


@dataclass
class BatchedStorageTierManifestReport:
    """Totals of batched storage tier manifests by unit."""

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


def build_batched_storage_tier_manifest_report(
    title: str,
    items: list[BatchedStorageTierManifest],
    clock: Clock,
) -> BatchedStorageTierManifestReport:
    groups: dict[str, list[BatchedStorageTierManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedStorageTierManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return BatchedStorageTierManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedStorageTierManifestDesk:
    """Moves batched storage tier manifests through their life cycle and keeps a journal of what it did."""

    store: BatchedStorageTierManifestStore
    validator: BatchedStorageTierManifestValidator
    clock: Clock
    journal: list[str]
    engine: BatchedStorageTierManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched storage tier manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedStorageTierManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched storage tier manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedStorageTierManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched storage tier manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_batched_storage_tier_manifest_desk(
    store: BatchedStorageTierManifestStore,
    clock: Clock,
) -> BatchedStorageTierManifestDesk:
    return BatchedStorageTierManifestDesk(
        store=store,
        validator=default_batched_storage_tier_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_storage_tier_manifest_engine(),
    )


def batched_storage_tier_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_batched_storage_tier_manifest_code(code: str) -> str:
    """Puts a batched storage tier manifest code in its canonical BSTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSTM-"):
        return clean
    return f"BSTM-{clean.replace(' ', '-')}"


def batched_storage_tier_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_batched_storage_tier_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-storage-tier-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_storage_tier_variances_for_manifest(
    items: list[CappedStorageTierVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_batched_storage_tier_manifests_from_variance(
    items: list[CappedStorageTierVariance],
) -> list[BatchedStorageTierManifest]:
    out: list[BatchedStorageTierManifest] = []
    for item in items:
        derived = new_batched_storage_tier_manifest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_batched_storage_tier_manifest(item: BatchedStorageTierManifest) -> str:
    return adaptive_storage_tier_audit_bucket(item.net_load())
