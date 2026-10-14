"""Batched audit bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class BatchedAuditBundleStatus(StrEnum):
    """Where a batched audit bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedAuditBundle:
    """A batched audit bundle. Its code is unique within a tenant."""

    code: str
    name: str
    duration_minutes: int
    floor_value: float
    external_ref: str
    timezone: str
    status: BatchedAuditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditBundleStatus) -> bool:
        match self.status:
            case BatchedAuditBundleStatus.CREATED:
                match next_:
                    case BatchedAuditBundleStatus.PUBLISHED | BatchedAuditBundleStatus.RETIRED:
                        return True
                return False
            case BatchedAuditBundleStatus.VALIDATED:
                return next_ == BatchedAuditBundleStatus.PUBLISHED
            case BatchedAuditBundleStatus.PUBLISHED:
                match next_:
                    case BatchedAuditBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedAuditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.floor_value * float(self.duration_minutes), 2)

    def copy(self) -> BatchedAuditBundle:
        return BatchedAuditBundle(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_audit_bundle(code: str, name: str) -> BatchedAuditBundle:
    """Starts a batched audit bundle in status created."""
    return BatchedAuditBundle(
        code=code,
        name=name,
        duration_minutes=0,
        floor_value=0.0,
        external_ref="",
        timezone="",
        status=BatchedAuditBundleStatus.CREATED,
    )


class BatchedAuditBundleRule(Protocol):
    """A rule a batched audit bundle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditBundle) -> list[str]: ...


@dataclass
class BatchedAuditBundleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAuditBundle) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditBundleRequiredCodeRule:
    message: str

    def check(self, item: BatchedAuditBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: BatchedAuditBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class BatchedAuditBundleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditBundle) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditBundleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAuditBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAuditBundleValidator:
    """Runs every rule of a batched audit bundle."""

    rules: list[BatchedAuditBundleRule]

    def validate(self, item: BatchedAuditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAuditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_bundle_validator() -> BatchedAuditBundleValidator:
    return BatchedAuditBundleValidator(
        rules=[BatchedAuditBundleDurationMinutesRangeRule(min=32, max=86400), BatchedAuditBundleRequiredCodeRule(message="batched audit bundle needs an entry"), BatchedAuditBundleAllowedNameRule(allowed=["scheduled"]), BatchedAuditBundleFloorValueRangeRule(min=5.7, max=1524.1), BatchedAuditBundleCodePrefixRule(prefix="Q")],
    )


class BatchedAuditBundleStore(Protocol):
    """Keeps batched audit bundles by code."""

    def find(self, code: str) -> BatchedAuditBundle | None: ...

    def save(self, item: BatchedAuditBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditBundle]: ...


@dataclass
class MemoryBatchedAuditBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditBundle]
    order: list[str]

    def find(self, code: str) -> BatchedAuditBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditBundle) -> None:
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

    def list(self) -> list[BatchedAuditBundle]:
        out: list[BatchedAuditBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_bundle_store() -> BatchedAuditBundleStore:
    return MemoryBatchedAuditBundleStore(items={}, order=[])


@dataclass
class CachedBatchedAuditBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditBundleStore
    entries: dict[str, BatchedAuditBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditBundle]:
        return self.inner.list()


def new_cached_batched_audit_bundle_store(
    inner: MemoryBatchedAuditBundleStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditBundleStore:
    return CachedBatchedAuditBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAuditBundleQuery:
    """Selects batched audit bundles. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditBundle]) -> list[BatchedAuditBundle]:
        matched: list[BatchedAuditBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_bundles(
    store: BatchedAuditBundleStore,
    query: BatchedAuditBundleQuery,
) -> list[BatchedAuditBundle]:
    return query.apply(store.list())


class BatchedAuditBundleModifier(Protocol):
    """One step of the batched audit bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAuditBundle, value: float) -> float: ...


@dataclass
class PercentBatchedAuditBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedAuditBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedAuditBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedAuditBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedAuditBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedAuditBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedAuditBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedAuditBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedAuditBundleFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: BatchedAuditBundle, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class BatchedAuditBundleEngine:
    """Runs the batched audit bundle steps in order and keeps a trace of each."""

    steps: list[BatchedAuditBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedAuditBundle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAuditBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_audit_bundle_engine(flags: Registry) -> BatchedAuditBundleEngine:
    return BatchedAuditBundleEngine(
        steps=[PercentBatchedAuditBundleAdjuster(percent=-21.3), NameBatchedAuditBundleAdjuster(factors={"south": 1.29, "central": 1.32, "retail": 0.8}), CapBatchedAuditBundleAdjuster(cap=18929.0), FlaggedBatchedAuditBundleAdjuster(flags=flags, flag="batched-audit-bundle-pending", percent=-4.5), BatchedAuditBundleFloorValueOffsetAdjuster(weight=1.06)],
        trace=[],
        floor=4.2,
        ceiling=76838.0,
    )


@dataclass
class BatchedAuditBundleView:
    """How screens and exports show a batched audit bundle."""

    code_text: str
    name: str
    duration_minutes: str
    floor_value: str
    external_ref: str
    timezone: str
    status_label: str


def to_batched_audit_bundle_view(item: BatchedAuditBundle) -> BatchedAuditBundleView:
    return BatchedAuditBundleView(
        code_text=item.code,
        name=item.name,
        duration_minutes=str(item.duration_minutes),
        floor_value=format(item.floor_value, ".2f"),
        external_ref=item.external_ref,
        timezone=truncate(item.timezone, 80),
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_bundle_views(items: list[BatchedAuditBundle]) -> list[BatchedAuditBundleView]:
    views: list[BatchedAuditBundleView] = []
    for item in items:
        views.append(to_batched_audit_bundle_view(item))
    return views


def sum_batched_audit_bundle_view(view: BatchedAuditBundleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_duration_minutes) + parsed_floor_value


@dataclass
class BatchedAuditBundleService:
    """Moves batched audit bundles through their life cycle and keeps a journal of what it did."""

    store: BatchedAuditBundleStore
    validator: BatchedAuditBundleValidator
    clock: Clock
    journal: list[str]
    engine: BatchedAuditBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedAuditBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedAuditBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_batched_audit_bundle_service(
    store: BatchedAuditBundleStore,
    clock: Clock,
    flags: Registry,
) -> BatchedAuditBundleService:
    return BatchedAuditBundleService(
        store=store,
        validator=default_batched_audit_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_audit_bundle_engine(flags),
    )


def merge_batched_audit_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_audit_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_batched_audit_bundle(score: float) -> str:
    """Names the band a batched audit bundle score falls in."""
    if score < 8.7:
        return "high"
    if score < 58.3:
        return "critical"
    if score < 75.4:
        return "ok"
    return "low"
