"""Storage tier batches: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class StorageTierBatchStatus(StrEnum):
    """Where a storage tier batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierBatch:
    """A storage tier batch as the storage tier team keeps it."""

    code: str
    label: str
    minimum: float
    window_days: int
    feature_name: str
    weight: float
    tags: list[str]
    row_count: int
    bytes_scanned: int
    notes: str
    status: StorageTierBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierBatchStatus) -> bool:
        match self.status:
            case StorageTierBatchStatus.NEW:
                return next_ == StorageTierBatchStatus.QUEUED or next_ == StorageTierBatchStatus.FAILED
            case StorageTierBatchStatus.QUEUED:
                match next_:
                    case StorageTierBatchStatus.RUNNING:
                        return True
                return False
            case StorageTierBatchStatus.RUNNING:
                return next_ == StorageTierBatchStatus.DONE
            case StorageTierBatchStatus.DONE:
                return next_ == StorageTierBatchStatus.FAILED
        return False

    def move_to(self, next_: StorageTierBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.minimum + float(self.window_days), 2)

    def copy(self) -> StorageTierBatch:
        return StorageTierBatch(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            window_days=self.window_days,
            feature_name=self.feature_name,
            weight=self.weight,
            tags=self.tags,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_batch(code: str, label: str) -> StorageTierBatch:
    """Starts a storage tier batch in status new."""
    return StorageTierBatch(
        code=code,
        label=label,
        minimum=0.0,
        window_days=0,
        feature_name="",
        weight=0.0,
        tags=[],
        row_count=0,
        bytes_scanned=0,
        notes="",
        status=StorageTierBatchStatus.NEW,
    )


class StorageTierBatchRule(Protocol):
    """A rule a storage tier batch must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierBatch) -> list[str]: ...


@dataclass
class StorageTierBatchWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierBatch) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierBatchNotesLengthRule:
    max_length: int

    def check(self, item: StorageTierBatch) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierBatchRequiredCodeRule:
    message: str

    def check(self, item: StorageTierBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierBatchRequiredLabelRule:
    message: str

    def check(self, item: StorageTierBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierBatchAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StorageTierBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class StorageTierBatchFeatureNameLengthRule:
    max_length: int

    def check(self, item: StorageTierBatch) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierBatchValidator:
    """Runs every rule of a storage tier batch."""

    rules: list[StorageTierBatchRule]

    def validate(self, item: StorageTierBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_batch_validator() -> StorageTierBatchValidator:
    return StorageTierBatchValidator(
        rules=[StorageTierBatchWindowDaysRangeRule(min=16, max=3600), StorageTierBatchNotesLengthRule(max_length=16), StorageTierBatchRequiredCodeRule(message="storage tier batch needs a value"), StorageTierBatchRequiredLabelRule(message="storage tier batch needs an entry"), StorageTierBatchAllowedLabelRule(allowed=["manual", "seasonal"]), StorageTierBatchFeatureNameLengthRule(max_length=3600)],
    )


class StorageTierBatchStore(Protocol):
    """Keeps storage tier batches by code."""

    def find(self, code: str) -> StorageTierBatch | None: ...

    def save(self, item: StorageTierBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierBatch]: ...


@dataclass
class MemoryStorageTierBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierBatch]
    order: list[str]

    def find(self, code: str) -> StorageTierBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierBatch) -> None:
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

    def list(self) -> list[StorageTierBatch]:
        out: list[StorageTierBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_batch_store() -> StorageTierBatchStore:
    return MemoryStorageTierBatchStore(items={}, order=[])


@dataclass
class CachedStorageTierBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierBatchStore
    entries: dict[str, StorageTierBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierBatch]:
        return self.inner.list()


def new_cached_storage_tier_batch_store(
    inner: MemoryStorageTierBatchStore,
    ttl: int,
    clock: Clock,
) -> StorageTierBatchStore:
    return CachedStorageTierBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierBatchQuery:
    """Selects storage tier batches. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierBatch]) -> list[StorageTierBatch]:
        matched: list[StorageTierBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_batches(store: StorageTierBatchStore, query: StorageTierBatchQuery) -> list[StorageTierBatch]:
    return query.apply(store.list())


class StorageTierBatchFactor(Protocol):
    """One step of the storage tier batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierBatch, value: float) -> float: ...


@dataclass
class PercentStorageTierBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierBatchWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: StorageTierBatch, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedStorageTierBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierBatchEngine:
    """Runs the storage tier batch steps in order and keeps a trace of each."""

    steps: list[StorageTierBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StorageTierBatch) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_storage_tier_batch_engine(flags: Registry) -> StorageTierBatchEngine:
    return StorageTierBatchEngine(
        steps=[PercentStorageTierBatchAdjuster(percent=1.9), MinimumStorageTierBatchAdjuster(minimum=49.5), StorageTierBatchWindowDaysOffsetAdjuster(weight=1.27), FlaggedStorageTierBatchAdjuster(flags=flags, flag="storage-tier-batch-fallback", percent=0.8)],
        trace=[],
        floor=4.8,
        ceiling=46964.9,
    )


@dataclass
class StorageTierBatchView:
    """How screens and exports show a storage tier batch."""

    code: str
    label: str
    minimum: str
    window_days_text: str
    feature_name: str
    weight: str
    row_count: str
    bytes_scanned: str
    notes_text: str
    status_label: str


def to_storage_tier_batch_view(item: StorageTierBatch) -> StorageTierBatchView:
    return StorageTierBatchView(
        code=item.code,
        label=item.label,
        minimum=format(item.minimum, ".2f"),
        window_days_text=str(item.window_days),
        feature_name=item.feature_name,
        weight=format(item.weight, ".2f"),
        row_count=str(item.row_count),
        bytes_scanned=str(item.bytes_scanned),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_batch_views(items: list[StorageTierBatch]) -> list[StorageTierBatchView]:
    views: list[StorageTierBatchView] = []
    for item in items:
        views.append(to_storage_tier_batch_view(item))
    return views


def sum_storage_tier_batch_view(view: StorageTierBatchView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_window_days = int(view.window_days_text)
    parsed_weight = float(view.weight)
    return parsed_minimum + float(parsed_window_days) + parsed_weight


def classify_storage_tier_batch(score: float) -> str:
    """Names the band a storage tier batch score falls in."""
    if score < 13.0:
        return "medium"
    if score < 56.5:
        return "watch"
    if score < 64.9:
        return "critical"
    if score < 83.5:
        return "high"
    return "ok"


def normalize_storage_tier_batch_code(code: str) -> str:
    """Puts a storage tier batch code in its canonical STB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STB-"):
        return clean
    return f"STB-{clean.replace(' ', '-')}"
