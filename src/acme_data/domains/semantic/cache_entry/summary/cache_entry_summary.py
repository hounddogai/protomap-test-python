"""Cache entry summaries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CacheEntrySummaryStatus(StrEnum):
    """Where a cache entry summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntrySummary:
    """The record of a cache entry summary and its current status."""

    code: str
    name: str
    column: str
    limit: int
    channel: str
    sequence: int
    archived: bool
    window_days: int
    ceiling: float
    quantity: int
    owner_id: str
    status: CacheEntrySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntrySummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntrySummaryStatus) -> bool:
        match self.status:
            case CacheEntrySummaryStatus.PLANNED:
                match next_:
                    case CacheEntrySummaryStatus.COMPLETED:
                        return True
                return False
            case CacheEntrySummaryStatus.SCHEDULED:
                match next_:
                    case CacheEntrySummaryStatus.CANCELLED:
                        return True
                return False
            case CacheEntrySummaryStatus.IN_PROGRESS:
                match next_:
                    case CacheEntrySummaryStatus.COMPLETED | CacheEntrySummaryStatus.CANCELLED:
                        return True
                return False
            case CacheEntrySummaryStatus.COMPLETED:
                match next_:
                    case CacheEntrySummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntrySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.ceiling + float(self.quantity), 2)

    def copy(self) -> CacheEntrySummary:
        return CacheEntrySummary(
            code=self.code,
            name=self.name,
            column=self.column,
            limit=self.limit,
            channel=self.channel,
            sequence=self.sequence,
            archived=self.archived,
            window_days=self.window_days,
            ceiling=self.ceiling,
            quantity=self.quantity,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cache_entry_summary(code: str, name: str) -> CacheEntrySummary:
    """Starts a cache entry summary in status planned."""
    return CacheEntrySummary(
        code=code,
        name=name,
        column="",
        limit=0,
        channel="",
        sequence=0,
        archived=False,
        window_days=0,
        ceiling=0.0,
        quantity=0,
        owner_id="",
        status=CacheEntrySummaryStatus.PLANNED,
    )


class CacheEntrySummaryRule(Protocol):
    """A rule a cache entry summary must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntrySummary) -> list[str]: ...


@dataclass
class CacheEntrySummaryNameLengthRule:
    max_length: int

    def check(self, item: CacheEntrySummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntrySummaryCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntrySummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntrySummaryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntrySummary) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntrySummaryRequiredCodeRule:
    message: str

    def check(self, item: CacheEntrySummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntrySummaryWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntrySummary) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class CacheEntrySummaryValidator:
    """Runs every rule of a cache entry summary."""

    rules: list[CacheEntrySummaryRule]

    def validate(self, item: CacheEntrySummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntrySummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntrySummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_summary_validator() -> CacheEntrySummaryValidator:
    return CacheEntrySummaryValidator(
        rules=[CacheEntrySummaryNameLengthRule(max_length=1000), CacheEntrySummaryCodePrefixRule(prefix="OPS"), CacheEntrySummaryCeilingRangeRule(min=8.5, max=4690.3), CacheEntrySummaryRequiredCodeRule(message="cache entry summary needs an entry"), CacheEntrySummaryWindowDaysRangeRule(min=3600, max=3600)],
    )


class CacheEntrySummaryStore(Protocol):
    """Keeps cache entry summaries by code."""

    def find(self, code: str) -> CacheEntrySummary | None: ...

    def save(self, item: CacheEntrySummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntrySummary]: ...


@dataclass
class MemoryCacheEntrySummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntrySummary]
    order: list[str]

    def find(self, code: str) -> CacheEntrySummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntrySummary) -> None:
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

    def list(self) -> list[CacheEntrySummary]:
        out: list[CacheEntrySummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_summary_store() -> CacheEntrySummaryStore:
    return MemoryCacheEntrySummaryStore(items={}, order=[])


@dataclass
class CachedCacheEntrySummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntrySummaryStore
    entries: dict[str, CacheEntrySummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntrySummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntrySummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntrySummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntrySummary]:
        return self.inner.list()


def new_cached_cache_entry_summary_store(
    inner: MemoryCacheEntrySummaryStore,
    ttl: int,
    clock: Clock,
) -> CacheEntrySummaryStore:
    return CachedCacheEntrySummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntrySummaryQuery:
    """Selects cache entry summaries. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntrySummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntrySummary]) -> list[CacheEntrySummary]:
        matched: list[CacheEntrySummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_summaries(
    store: CacheEntrySummaryStore,
    query: CacheEntrySummaryQuery,
) -> list[CacheEntrySummary]:
    return query.apply(store.list())


class CacheEntrySummaryStep(Protocol):
    """One step of the cache entry summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntrySummary, value: float) -> float: ...


@dataclass
class RoundingCacheEntrySummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntrySummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCacheEntrySummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntrySummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCacheEntrySummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntrySummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCacheEntrySummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntrySummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CacheEntrySummaryQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: CacheEntrySummary, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedCacheEntrySummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntrySummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntrySummaryEngine:
    """Runs the cache entry summary steps in order and keeps a trace of each."""

    steps: list[CacheEntrySummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntrySummary) -> float:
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

    def evaluate_all(self, items: list[CacheEntrySummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_summary_engine(flags: Registry) -> CacheEntrySummaryEngine:
    return CacheEntrySummaryEngine(
        steps=[RoundingCacheEntrySummaryAdjuster(step=5.0), CapCacheEntrySummaryAdjuster(cap=7971.0), PercentCacheEntrySummaryAdjuster(percent=3.2), TieredCacheEntrySummaryAdjuster(bounds=[2244.0, 3596.0, 5196.0, 6403.0], rates=[1.12, 1.16, 1.18, 1.04]), CacheEntrySummaryQuantityOffsetAdjuster(weight=0.55), FlaggedCacheEntrySummaryAdjuster(flags=flags, flag="cache-entry-summary-seasonal", percent=-4.9)],
        trace=[],
        floor=3.7,
        ceiling=11306.8,
    )


@dataclass
class CacheEntrySummaryView:
    """How screens and exports show a cache entry summary."""

    code: str
    name: str
    column_text: str
    limit: str
    channel: str
    sequence_text: str
    archived: str
    window_days: str
    ceiling_text: str
    quantity: str
    owner_id: str
    status_label: str


def to_cache_entry_summary_view(item: CacheEntrySummary) -> CacheEntrySummaryView:
    return CacheEntrySummaryView(
        code=truncate(item.code, 80),
        name=item.name,
        column_text=item.column,
        limit=str(item.limit),
        channel=truncate(item.channel, 120),
        sequence_text=str(item.sequence),
        archived=f"{item.archived}",
        window_days=str(item.window_days),
        ceiling_text=format(item.ceiling, ".2f"),
        quantity=str(item.quantity),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_summary_views(items: list[CacheEntrySummary]) -> list[CacheEntrySummaryView]:
    views: list[CacheEntrySummaryView] = []
    for item in items:
        views.append(to_cache_entry_summary_view(item))
    return views


def sum_cache_entry_summary_view(view: CacheEntrySummaryView) -> float:
    parsed_limit = int(view.limit)
    parsed_sequence = int(view.sequence_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_limit) + float(parsed_sequence) + float(parsed_window_days)


def cache_entry_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_cache_entry_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cache_entry_summary(score: float) -> str:
    """Names the band a cache entry summary score falls in."""
    if score < 22.7:
        return "high"
    if score < 60.9:
        return "watch"
    return "critical"


def merge_cache_entry_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
