"""Global storage tier batches: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.preference.primary_storage_tier_agreement import (
    PrimaryStorageTierAgreement,
    normalize_primary_storage_tier_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalStorageTierBatchStatus(StrEnum):
    """Where a global storage tier batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalStorageTierBatch:
    """One global storage tier batch, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    batch_size: int
    rate: float
    attributes: dict[str, str]
    maximum: float
    region: str
    retries: int
    category: str
    tags: list[str]
    status: GlobalStorageTierBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStorageTierBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalStorageTierBatchStatus) -> bool:
        match self.status:
            case GlobalStorageTierBatchStatus.CREATED:
                return next_ == GlobalStorageTierBatchStatus.PUBLISHED or next_ == GlobalStorageTierBatchStatus.RETIRED
            case GlobalStorageTierBatchStatus.VALIDATED:
                return next_ == GlobalStorageTierBatchStatus.PUBLISHED or next_ == GlobalStorageTierBatchStatus.RETIRED
            case GlobalStorageTierBatchStatus.PUBLISHED:
                match next_:
                    case GlobalStorageTierBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalStorageTierBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global storage tier batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global storage tier batch'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.maximum + float(self.retries), 2)

    def copy(self) -> GlobalStorageTierBatch:
        return GlobalStorageTierBatch(
            code=self.code,
            title=self.title,
            drift=self.drift,
            batch_size=self.batch_size,
            rate=self.rate,
            attributes=self.attributes,
            maximum=self.maximum,
            region=self.region,
            retries=self.retries,
            category=self.category,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_storage_tier_batch(code: str, title: str) -> GlobalStorageTierBatch:
    """Starts a global storage tier batch in status created."""
    return GlobalStorageTierBatch(
        code=code,
        title=title,
        drift=0.0,
        batch_size=0,
        rate=0.0,
        attributes={},
        maximum=0.0,
        region="",
        retries=0,
        category="",
        tags=[],
        status=GlobalStorageTierBatchStatus.CREATED,
    )


class GlobalStorageTierBatchRule(Protocol):
    """A rule a global storage tier batch must pass. Check returns its problems, or none."""

    def check(self, item: GlobalStorageTierBatch) -> list[str]: ...


@dataclass
class GlobalStorageTierBatchCodePrefixRule:
    prefix: str

    def check(self, item: GlobalStorageTierBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalStorageTierBatchDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalStorageTierBatch) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class GlobalStorageTierBatchRequiredCodeRule:
    message: str

    def check(self, item: GlobalStorageTierBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalStorageTierBatchTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalStorageTierBatch) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalStorageTierBatchValidator:
    """Runs every rule of a global storage tier batch."""

    rules: list[GlobalStorageTierBatchRule]

    def validate(self, item: GlobalStorageTierBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalStorageTierBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalStorageTierBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_storage_tier_batch_validator() -> GlobalStorageTierBatchValidator:
    return GlobalStorageTierBatchValidator(
        rules=[GlobalStorageTierBatchCodePrefixRule(prefix="Q"), GlobalStorageTierBatchDriftRangeRule(min=1.2, max=3228.6), GlobalStorageTierBatchRequiredCodeRule(message="global storage tier batch needs this field"), GlobalStorageTierBatchTagsLimitRule(max_count=1000, banned=["batched", "tiered"])],
    )


class GlobalStorageTierBatchStore(Protocol):
    """Keeps global storage tier batches by code."""

    def find(self, code: str) -> GlobalStorageTierBatch | None: ...

    def save(self, item: GlobalStorageTierBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalStorageTierBatch]: ...


@dataclass
class MemoryGlobalStorageTierBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalStorageTierBatch]
    order: list[str]

    def find(self, code: str) -> GlobalStorageTierBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalStorageTierBatch) -> None:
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

    def list(self) -> list[GlobalStorageTierBatch]:
        out: list[GlobalStorageTierBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_storage_tier_batch_store() -> GlobalStorageTierBatchStore:
    return MemoryGlobalStorageTierBatchStore(items={}, order=[])


@dataclass
class CachedGlobalStorageTierBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalStorageTierBatchStore
    entries: dict[str, GlobalStorageTierBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalStorageTierBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalStorageTierBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalStorageTierBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalStorageTierBatch]:
        return self.inner.list()


def new_cached_global_storage_tier_batch_store(
    inner: MemoryGlobalStorageTierBatchStore,
    ttl: int,
    clock: Clock,
) -> GlobalStorageTierBatchStore:
    return CachedGlobalStorageTierBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalStorageTierBatchQuery:
    """Selects global storage tier batches. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalStorageTierBatch) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalStorageTierBatch]) -> list[GlobalStorageTierBatch]:
        matched: list[GlobalStorageTierBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_storage_tier_batches(
    store: GlobalStorageTierBatchStore,
    query: GlobalStorageTierBatchQuery,
) -> list[GlobalStorageTierBatch]:
    return query.apply(store.list())


class GlobalStorageTierBatchAdjuster(Protocol):
    """One step of the global storage tier batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalStorageTierBatch, value: float) -> float: ...


@dataclass
class GlobalStorageTierBatchMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: GlobalStorageTierBatch, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentGlobalStorageTierBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalStorageTierBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalStorageTierBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalStorageTierBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionGlobalStorageTierBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlobalStorageTierBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalStorageTierBatchEngine:
    """Runs the global storage tier batch steps in order and keeps a trace of each."""

    steps: list[GlobalStorageTierBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalStorageTierBatch) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalStorageTierBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_storage_tier_batch_engine() -> GlobalStorageTierBatchEngine:
    return GlobalStorageTierBatchEngine(
        steps=[GlobalStorageTierBatchMaximumOffsetAdjuster(weight=0.24), PercentGlobalStorageTierBatchAdjuster(percent=16.9), CapGlobalStorageTierBatchAdjuster(cap=37304.0), RegionGlobalStorageTierBatchAdjuster(factors={"north": 0.75, "east": 1.2, "online": 0.71})],
        trace=[],
        floor=4.4,
        ceiling=3847.2,
    )


@dataclass
class GlobalStorageTierBatchReport:
    """Totals of global storage tier batches by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_storage_tier_batch_report(
    title: str,
    items: list[GlobalStorageTierBatch],
    clock: Clock,
) -> GlobalStorageTierBatchReport:
    groups: dict[str, list[GlobalStorageTierBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalStorageTierBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return GlobalStorageTierBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalStorageTierBatchCoordinator:
    """Moves global storage tier batches through their life cycle and keeps a journal of what it did."""

    store: GlobalStorageTierBatchStore
    validator: GlobalStorageTierBatchValidator
    clock: Clock
    journal: list[str]
    engine: GlobalStorageTierBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalStorageTierBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalStorageTierBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global storage tier batch {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_global_storage_tier_batch_coordinator(
    store: GlobalStorageTierBatchStore,
    clock: Clock,
) -> GlobalStorageTierBatchCoordinator:
    return GlobalStorageTierBatchCoordinator(
        store=store,
        validator=default_global_storage_tier_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_global_storage_tier_batch_engine(),
    )


def global_storage_tier_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def global_storage_tier_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_global_storage_tier_batch(score: float) -> str:
    """Names the band a global storage tier batch score falls in."""
    if score < 53.7:
        return "critical"
    if score < 94.6:
        return "medium"
    if score < 96.7:
        return "elevated"
    return "ok"


def summarize_primary_storage_tier_agreements_for_batch(
    items: list[PrimaryStorageTierAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_global_storage_tier_batches_from_agreement(
    items: list[PrimaryStorageTierAgreement],
) -> list[GlobalStorageTierBatch]:
    out: list[GlobalStorageTierBatch] = []
    for item in items:
        derived = new_global_storage_tier_batch(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_global_storage_tier_batch(item: GlobalStorageTierBatch) -> str:
    return normalize_primary_storage_tier_agreement_code(item.code)
