"""Tiered measure checkpoints: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.batch.dimension_manifest import classify_dimension_manifest
from acme_data.domains.semantic.dimension.batch.pending_dimension_quota import PendingDimensionQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class TieredMeasureCheckpointStatus(StrEnum):
    """Where a tiered measure checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredMeasureCheckpoint:
    """A tiered measure checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    schema_version: int
    created_at: int
    limit: int
    version: int
    window_days: int
    status: TieredMeasureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMeasureCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredMeasureCheckpointStatus) -> bool:
        match self.status:
            case TieredMeasureCheckpointStatus.DRAFT:
                match next_:
                    case TieredMeasureCheckpointStatus.PENDING:
                        return True
                return False
            case TieredMeasureCheckpointStatus.PENDING:
                match next_:
                    case TieredMeasureCheckpointStatus.ACTIVE | TieredMeasureCheckpointStatus.CLOSED:
                        return True
                return False
            case TieredMeasureCheckpointStatus.ACTIVE:
                return next_ == TieredMeasureCheckpointStatus.SUSPENDED or next_ == TieredMeasureCheckpointStatus.CLOSED
            case TieredMeasureCheckpointStatus.SUSPENDED:
                return next_ == TieredMeasureCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: TieredMeasureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered measure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(float(self.window_days) - float(self.limit), 2)

    def copy(self) -> TieredMeasureCheckpoint:
        return TieredMeasureCheckpoint(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            schema_version=self.schema_version,
            created_at=self.created_at,
            limit=self.limit,
            version=self.version,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_measure_checkpoint(code: str, title: str) -> TieredMeasureCheckpoint:
    """Starts a tiered measure checkpoint in status draft."""
    return TieredMeasureCheckpoint(
        code=code,
        title=title,
        checksum="",
        schema_version=0,
        created_at=0,
        limit=0,
        version=0,
        window_days=0,
        status=TieredMeasureCheckpointStatus.DRAFT,
    )


class TieredMeasureCheckpointRule(Protocol):
    """A rule a tiered measure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TieredMeasureCheckpoint) -> list[str]: ...


@dataclass
class TieredMeasureCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: TieredMeasureCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMeasureCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: TieredMeasureCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredMeasureCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredMeasureCheckpoint) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class TieredMeasureCheckpointSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredMeasureCheckpoint) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class TieredMeasureCheckpointValidator:
    """Runs every rule of a tiered measure checkpoint."""

    rules: list[TieredMeasureCheckpointRule]

    def validate(self, item: TieredMeasureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMeasureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMeasureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_measure_checkpoint_validator() -> TieredMeasureCheckpointValidator:
    return TieredMeasureCheckpointValidator(
        rules=[TieredMeasureCheckpointCodeLengthRule(max_length=120), TieredMeasureCheckpointCodePrefixRule(prefix="REF"), TieredMeasureCheckpointVersionRangeRule(min=1000, max=86400), TieredMeasureCheckpointSchemaVersionRangeRule(min=80, max=120)],
    )


class TieredMeasureCheckpointStore(Protocol):
    """Keeps tiered measure checkpoints by code."""

    def find(self, code: str) -> TieredMeasureCheckpoint | None: ...

    def save(self, item: TieredMeasureCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMeasureCheckpoint]: ...


@dataclass
class MemoryTieredMeasureCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMeasureCheckpoint]
    order: list[str]

    def find(self, code: str) -> TieredMeasureCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMeasureCheckpoint) -> None:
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

    def list(self) -> list[TieredMeasureCheckpoint]:
        out: list[TieredMeasureCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_measure_checkpoint_store() -> TieredMeasureCheckpointStore:
    return MemoryTieredMeasureCheckpointStore(items={}, order=[])


@dataclass
class CachedTieredMeasureCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMeasureCheckpointStore
    entries: dict[str, TieredMeasureCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMeasureCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMeasureCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMeasureCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMeasureCheckpoint]:
        return self.inner.list()


def new_cached_tiered_measure_checkpoint_store(
    inner: MemoryTieredMeasureCheckpointStore,
    ttl: int,
    clock: Clock,
) -> TieredMeasureCheckpointStore:
    return CachedTieredMeasureCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMeasureCheckpointQuery:
    """Selects tiered measure checkpoints. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMeasureCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMeasureCheckpoint]) -> list[TieredMeasureCheckpoint]:
        matched: list[TieredMeasureCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_measure_checkpoints(
    store: TieredMeasureCheckpointStore,
    query: TieredMeasureCheckpointQuery,
) -> list[TieredMeasureCheckpoint]:
    return query.apply(store.list())


class TieredMeasureCheckpointModifier(Protocol):
    """One step of the tiered measure checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMeasureCheckpoint, value: float) -> float: ...


@dataclass
class TitleTieredMeasureCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredMeasureCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMeasureCheckpointVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: TieredMeasureCheckpoint, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class TieredTieredMeasureCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMeasureCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredMeasureCheckpointEngine:
    """Runs the tiered measure checkpoint steps in order and keeps a trace of each."""

    steps: list[TieredMeasureCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredMeasureCheckpoint) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredMeasureCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_measure_checkpoint_engine() -> TieredMeasureCheckpointEngine:
    return TieredMeasureCheckpointEngine(
        steps=[TitleTieredMeasureCheckpointAdjuster(factors={"south": 0.89, "central": 1.32}), TieredMeasureCheckpointVersionOffsetAdjuster(weight=0.71), TieredTieredMeasureCheckpointAdjuster(bounds=[2872.0, 4236.0], rates=[0.87, 1.0])],
        trace=[],
        floor=4.3,
        ceiling=91309.1,
    )


@dataclass
class TieredMeasureCheckpointView:
    """How screens and exports show a tiered measure checkpoint."""

    code_text: str
    title_text: str
    checksum_text: str
    schema_version: str
    created_at: str
    limit_text: str
    version: str
    window_days: str
    status_label: str


def to_tiered_measure_checkpoint_view(item: TieredMeasureCheckpoint) -> TieredMeasureCheckpointView:
    return TieredMeasureCheckpointView(
        code_text=item.code,
        title_text=item.title,
        checksum_text=item.checksum,
        schema_version=str(item.schema_version),
        created_at=str(item.created_at),
        limit_text=str(item.limit),
        version=str(item.version),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_measure_checkpoint_views(items: list[TieredMeasureCheckpoint]) -> list[TieredMeasureCheckpointView]:
    views: list[TieredMeasureCheckpointView] = []
    for item in items:
        views.append(to_tiered_measure_checkpoint_view(item))
    return views


def sum_tiered_measure_checkpoint_view(view: TieredMeasureCheckpointView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_created_at = int(view.created_at)
    parsed_limit = int(view.limit_text)
    return float(parsed_schema_version) + float(parsed_created_at) + float(parsed_limit)


@dataclass
class TieredMeasureCheckpointManager:
    """Moves tiered measure checkpoints through their life cycle and keeps a journal of what it did."""

    store: TieredMeasureCheckpointStore
    validator: TieredMeasureCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: TieredMeasureCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered measure checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMeasureCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered measure checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMeasureCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered measure checkpoint {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_measure_checkpoint_manager(
    store: TieredMeasureCheckpointStore,
    clock: Clock,
) -> TieredMeasureCheckpointManager:
    return TieredMeasureCheckpointManager(
        store=store,
        validator=default_tiered_measure_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_measure_checkpoint_engine(),
    )


def tiered_measure_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5678.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5678.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_measure_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_dimension_quotas_for_checkpoint(items: list[PendingDimensionQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tiered_measure_checkpoints_from_quota(
    items: list[PendingDimensionQuota],
) -> list[TieredMeasureCheckpoint]:
    out: list[TieredMeasureCheckpoint] = []
    for item in items:
        derived = new_tiered_measure_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_tiered_measure_checkpoint(item: TieredMeasureCheckpoint) -> str:
    return classify_dimension_manifest(item.projected_load())
