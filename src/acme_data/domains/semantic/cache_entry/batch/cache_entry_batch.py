"""Cache entry batches: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CacheEntryBatchStatus(StrEnum):
    """Where a cache entry batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryBatch:
    """One cache entry batch, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    bytes_scanned: int
    channel: str
    owner_team: str
    timezone: str
    feature_name: str
    status: CacheEntryBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryBatchStatus) -> bool:
        match self.status:
            case CacheEntryBatchStatus.CREATED:
                match next_:
                    case CacheEntryBatchStatus.VALIDATED | CacheEntryBatchStatus.RETIRED:
                        return True
                return False
            case CacheEntryBatchStatus.VALIDATED:
                match next_:
                    case CacheEntryBatchStatus.PUBLISHED | CacheEntryBatchStatus.RETIRED:
                        return True
                return False
            case CacheEntryBatchStatus.PUBLISHED:
                return next_ == CacheEntryBatchStatus.RETIRED
        return False

    def move_to(self, next_: CacheEntryBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> CacheEntryBatch:
        return CacheEntryBatch(
            code=self.code,
            title=self.title,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            owner_team=self.owner_team,
            timezone=self.timezone,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cache_entry_batch(code: str, title: str) -> CacheEntryBatch:
    """Starts a cache entry batch in status created."""
    return CacheEntryBatch(
        code=code,
        title=title,
        description="",
        bytes_scanned=0,
        channel="",
        owner_team="",
        timezone="",
        feature_name="",
        status=CacheEntryBatchStatus.CREATED,
    )


class CacheEntryBatchRule(Protocol):
    """A rule a cache entry batch must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryBatch) -> list[str]: ...


@dataclass
class CacheEntryBatchRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryBatchRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryBatchDescriptionLengthRule:
    max_length: int

    def check(self, item: CacheEntryBatch) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryBatchValidator:
    """Runs every rule of a cache entry batch."""

    rules: list[CacheEntryBatchRule]

    def validate(self, item: CacheEntryBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_batch_validator() -> CacheEntryBatchValidator:
    return CacheEntryBatchValidator(
        rules=[CacheEntryBatchRequiredCodeRule(message="cache entry batch needs this field"), CacheEntryBatchRequiredTitleRule(message="cache entry batch needs this field"), CacheEntryBatchDescriptionLengthRule(max_length=32)],
    )


class CacheEntryBatchStore(Protocol):
    """Keeps cache entry batches by code."""

    def find(self, code: str) -> CacheEntryBatch | None: ...

    def save(self, item: CacheEntryBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryBatch]: ...


@dataclass
class MemoryCacheEntryBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryBatch]
    order: list[str]

    def find(self, code: str) -> CacheEntryBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryBatch) -> None:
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

    def list(self) -> list[CacheEntryBatch]:
        out: list[CacheEntryBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_batch_store() -> CacheEntryBatchStore:
    return MemoryCacheEntryBatchStore(items={}, order=[])


@dataclass
class CachedCacheEntryBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryBatchStore
    entries: dict[str, CacheEntryBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryBatch]:
        return self.inner.list()


def new_cached_cache_entry_batch_store(
    inner: MemoryCacheEntryBatchStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryBatchStore:
    return CachedCacheEntryBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryBatchQuery:
    """Selects cache entry batches. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryBatch) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryBatch]) -> list[CacheEntryBatch]:
        matched: list[CacheEntryBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_batches(store: CacheEntryBatchStore, query: CacheEntryBatchQuery) -> list[CacheEntryBatch]:
    return query.apply(store.list())


class CacheEntryBatchStep(Protocol):
    """One step of the cache entry batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryBatch, value: float) -> float: ...


@dataclass
class RoundingCacheEntryBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCacheEntryBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCacheEntryBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCacheEntryBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryBatchBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CacheEntryBatch, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CacheEntryBatchEngine:
    """Runs the cache entry batch steps in order and keeps a trace of each."""

    steps: list[CacheEntryBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_batch_engine(flags: Registry) -> CacheEntryBatchEngine:
    return CacheEntryBatchEngine(
        steps=[RoundingCacheEntryBatchAdjuster(step=0.25), TieredCacheEntryBatchAdjuster(bounds=[4176.0, 4532.0], rates=[0.82, 1.07]), CapCacheEntryBatchAdjuster(cap=9876.0), FlaggedCacheEntryBatchAdjuster(flags=flags, flag="cache-entry-batch-regional", percent=-0.4), CacheEntryBatchBytesScannedOffsetAdjuster(weight=0.31)],
        trace=[],
        floor=1.2,
        ceiling=8421.3,
    )


@dataclass
class CacheEntryBatchView:
    """How screens and exports show a cache entry batch."""

    code_text: str
    title: str
    description: str
    bytes_scanned: str
    channel_text: str
    owner_team: str
    timezone: str
    feature_name: str
    status_label: str


def to_cache_entry_batch_view(item: CacheEntryBatch) -> CacheEntryBatchView:
    return CacheEntryBatchView(
        code_text=item.code,
        title=item.title,
        description=item.description,
        bytes_scanned=str(item.bytes_scanned),
        channel_text=item.channel,
        owner_team=item.owner_team,
        timezone=item.timezone,
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_batch_views(items: list[CacheEntryBatch]) -> list[CacheEntryBatchView]:
    views: list[CacheEntryBatchView] = []
    for item in items:
        views.append(to_cache_entry_batch_view(item))
    return views


def sum_cache_entry_batch_view(view: CacheEntryBatchView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class CacheEntryBatchManager:
    """Moves cache entry batches through their life cycle and keeps a journal of what it did."""

    store: CacheEntryBatchStore
    validator: CacheEntryBatchValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry batch {code} not found")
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


def new_cache_entry_batch_manager(
    store: CacheEntryBatchStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryBatchManager:
    return CacheEntryBatchManager(
        store=store,
        validator=default_cache_entry_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_batch_engine(flags),
    )


def normalize_cache_entry_batch_code(code: str) -> str:
    """Puts a cache entry batch code in its canonical CEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEB-"):
        return clean
    return f"CEB-{clean.replace(' ', '-')}"


def probe_cache_entry_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def cache_entry_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
