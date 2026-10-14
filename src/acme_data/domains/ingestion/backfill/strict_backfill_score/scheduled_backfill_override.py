"""Scheduled backfill overrides: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.estimate.fallback_mapping_tier import fallback_mapping_tier_bucket
from acme_data.domains.ingestion.mapping.estimate.global_mapping_estimate import GlobalMappingEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledBackfillOverrideStatus(StrEnum):
    """Where a scheduled backfill override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledBackfillOverride:
    """A scheduled backfill override as the backfill team keeps it."""

    code: str
    name: str
    revision: int
    bytes_scanned: int
    dataset_id: str
    status: ScheduledBackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBackfillOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledBackfillOverrideStatus) -> bool:
        match self.status:
            case ScheduledBackfillOverrideStatus.CREATED:
                match next_:
                    case ScheduledBackfillOverrideStatus.PUBLISHED:
                        return True
                return False
            case ScheduledBackfillOverrideStatus.VALIDATED:
                return next_ == ScheduledBackfillOverrideStatus.PUBLISHED or next_ == ScheduledBackfillOverrideStatus.RETIRED
            case ScheduledBackfillOverrideStatus.PUBLISHED:
                return next_ == ScheduledBackfillOverrideStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledBackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) * float(self.revision), 2)

    def copy(self) -> ScheduledBackfillOverride:
        return ScheduledBackfillOverride(
            code=self.code,
            name=self.name,
            revision=self.revision,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_backfill_override(code: str, name: str) -> ScheduledBackfillOverride:
    """Starts a scheduled backfill override in status created."""
    return ScheduledBackfillOverride(
        code=code,
        name=name,
        revision=0,
        bytes_scanned=0,
        dataset_id="",
        status=ScheduledBackfillOverrideStatus.CREATED,
    )


class ScheduledBackfillOverrideRule(Protocol):
    """A rule a scheduled backfill override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBackfillOverride) -> list[str]: ...


@dataclass
class ScheduledBackfillOverrideNameLengthRule:
    max_length: int

    def check(self, item: ScheduledBackfillOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBackfillOverrideRequiredCodeRule:
    message: str

    def check(self, item: ScheduledBackfillOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBackfillOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledBackfillOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBackfillOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledBackfillOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class ScheduledBackfillOverrideRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBackfillOverride) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBackfillOverrideValidator:
    """Runs every rule of a scheduled backfill override."""

    rules: list[ScheduledBackfillOverrideRule]

    def validate(self, item: ScheduledBackfillOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledBackfillOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBackfillOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_backfill_override_validator() -> ScheduledBackfillOverrideValidator:
    return ScheduledBackfillOverrideValidator(
        rules=[ScheduledBackfillOverrideNameLengthRule(max_length=32), ScheduledBackfillOverrideRequiredCodeRule(message="scheduled backfill override needs a value"), ScheduledBackfillOverrideCodeLengthRule(max_length=3600), ScheduledBackfillOverrideAllowedNameRule(allowed=["capped", "default", "adaptive"]), ScheduledBackfillOverrideRevisionRangeRule(min=16, max=32)],
    )


class ScheduledBackfillOverrideStore(Protocol):
    """Keeps scheduled backfill overrides by code."""

    def find(self, code: str) -> ScheduledBackfillOverride | None: ...

    def save(self, item: ScheduledBackfillOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBackfillOverride]: ...


@dataclass
class MemoryScheduledBackfillOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBackfillOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledBackfillOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBackfillOverride) -> None:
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

    def list(self) -> list[ScheduledBackfillOverride]:
        out: list[ScheduledBackfillOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_backfill_override_store() -> ScheduledBackfillOverrideStore:
    return MemoryScheduledBackfillOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledBackfillOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBackfillOverrideStore
    entries: dict[str, ScheduledBackfillOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBackfillOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBackfillOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBackfillOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBackfillOverride]:
        return self.inner.list()


def new_cached_scheduled_backfill_override_store(
    inner: MemoryScheduledBackfillOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBackfillOverrideStore:
    return CachedScheduledBackfillOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBackfillOverrideQuery:
    """Selects scheduled backfill overrides. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBackfillOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBackfillOverride]) -> list[ScheduledBackfillOverride]:
        matched: list[ScheduledBackfillOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_backfill_overrides(
    store: ScheduledBackfillOverrideStore,
    query: ScheduledBackfillOverrideQuery,
) -> list[ScheduledBackfillOverride]:
    return query.apply(store.list())


class ScheduledBackfillOverrideFactor(Protocol):
    """One step of the scheduled backfill override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float: ...


@dataclass
class MinimumScheduledBackfillOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameScheduledBackfillOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledBackfillOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledBackfillOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledBackfillOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduledBackfillOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledBackfillOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledBackfillOverrideEngine:
    """Runs the scheduled backfill override steps in order and keeps a trace of each."""

    steps: list[ScheduledBackfillOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledBackfillOverride) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledBackfillOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_backfill_override_engine() -> ScheduledBackfillOverrideEngine:
    return ScheduledBackfillOverrideEngine(
        steps=[MinimumScheduledBackfillOverrideAdjuster(minimum=32.9), NameScheduledBackfillOverrideAdjuster(factors={"west": 1.18, "central": 1.34, "north": 0.98}), CapScheduledBackfillOverrideAdjuster(cap=17398.0), TieredScheduledBackfillOverrideAdjuster(bounds=[3475.0, 3669.0, 7884.0, 8791.0], rates=[1.01, 0.99, 1.1, 0.91]), RoundingScheduledBackfillOverrideAdjuster(step=0.1), PercentScheduledBackfillOverrideAdjuster(percent=-4.7)],
        trace=[],
        floor=0.2,
        ceiling=41431.1,
    )


@dataclass
class ScheduledBackfillOverrideView:
    """How screens and exports show a scheduled backfill override."""

    code: str
    name: str
    revision: str
    bytes_scanned_text: str
    dataset_id_text: str
    status_label: str


def to_scheduled_backfill_override_view(item: ScheduledBackfillOverride) -> ScheduledBackfillOverrideView:
    return ScheduledBackfillOverrideView(
        code=item.code,
        name=item.name,
        revision=str(item.revision),
        bytes_scanned_text=str(item.bytes_scanned),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_backfill_override_views(
    items: list[ScheduledBackfillOverride],
) -> list[ScheduledBackfillOverrideView]:
    views: list[ScheduledBackfillOverrideView] = []
    for item in items:
        views.append(to_scheduled_backfill_override_view(item))
    return views


def sum_scheduled_backfill_override_view(view: ScheduledBackfillOverrideView) -> float:
    parsed_revision = int(view.revision)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_revision) + float(parsed_bytes_scanned)


def probe_scheduled_backfill_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-backfill-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_backfill_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_backfill_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_scheduled_backfill_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_mapping_estimates_for_override(items: list[GlobalMappingEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_scheduled_backfill_overrides_from_estimate(
    items: list[GlobalMappingEstimate],
) -> list[ScheduledBackfillOverride]:
    out: list[ScheduledBackfillOverride] = []
    for item in items:
        derived = new_scheduled_backfill_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_scheduled_backfill_override(item: ScheduledBackfillOverride) -> str:
    return fallback_mapping_tier_bucket(item.weighted_value())
