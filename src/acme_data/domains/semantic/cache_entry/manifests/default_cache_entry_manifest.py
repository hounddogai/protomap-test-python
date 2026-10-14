"""Default cache entry manifests: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCacheEntryManifestStatus(StrEnum):
    """Where a default cache entry manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultCacheEntryManifest:
    """A default cache entry manifest as the cache entry team keeps it."""

    code: str
    name: str
    pinned: bool
    summary: str
    window_days: int
    margin: float
    visible: bool
    unit: str
    revision: int
    status: DefaultCacheEntryManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCacheEntryManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultCacheEntryManifestStatus) -> bool:
        match self.status:
            case DefaultCacheEntryManifestStatus.DRAFT:
                match next_:
                    case DefaultCacheEntryManifestStatus.CLOSED:
                        return True
                return False
            case DefaultCacheEntryManifestStatus.PENDING:
                return next_ == DefaultCacheEntryManifestStatus.ACTIVE or next_ == DefaultCacheEntryManifestStatus.CLOSED
            case DefaultCacheEntryManifestStatus.ACTIVE:
                return next_ == DefaultCacheEntryManifestStatus.SUSPENDED or next_ == DefaultCacheEntryManifestStatus.CLOSED
            case DefaultCacheEntryManifestStatus.SUSPENDED:
                match next_:
                    case DefaultCacheEntryManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCacheEntryManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cache entry manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'default cache entry manifest'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.window_days) - float(self.revision), 2)

    def copy(self) -> DefaultCacheEntryManifest:
        return DefaultCacheEntryManifest(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            summary=self.summary,
            window_days=self.window_days,
            margin=self.margin,
            visible=self.visible,
            unit=self.unit,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_cache_entry_manifest(code: str, name: str) -> DefaultCacheEntryManifest:
    """Starts a default cache entry manifest in status draft."""
    return DefaultCacheEntryManifest(
        code=code,
        name=name,
        pinned=False,
        summary="",
        window_days=0,
        margin=0.0,
        visible=False,
        unit="",
        revision=0,
        status=DefaultCacheEntryManifestStatus.DRAFT,
    )


class DefaultCacheEntryManifestRule(Protocol):
    """A rule a default cache entry manifest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCacheEntryManifest) -> list[str]: ...


@dataclass
class DefaultCacheEntryManifestSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryManifestCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryManifestUnitLengthRule:
    max_length: int

    def check(self, item: DefaultCacheEntryManifest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCacheEntryManifestCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCacheEntryManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCacheEntryManifestValidator:
    """Runs every rule of a default cache entry manifest."""

    rules: list[DefaultCacheEntryManifestRule]

    def validate(self, item: DefaultCacheEntryManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCacheEntryManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCacheEntryManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cache_entry_manifest_validator() -> DefaultCacheEntryManifestValidator:
    return DefaultCacheEntryManifestValidator(
        rules=[DefaultCacheEntryManifestSummaryLengthRule(max_length=64), DefaultCacheEntryManifestCodeLengthRule(max_length=1000), DefaultCacheEntryManifestUnitLengthRule(max_length=86400), DefaultCacheEntryManifestCodePrefixRule(prefix="Q")],
    )


class DefaultCacheEntryManifestStore(Protocol):
    """Keeps default cache entry manifests by code."""

    def find(self, code: str) -> DefaultCacheEntryManifest | None: ...

    def save(self, item: DefaultCacheEntryManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCacheEntryManifest]: ...


@dataclass
class MemoryDefaultCacheEntryManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCacheEntryManifest]
    order: list[str]

    def find(self, code: str) -> DefaultCacheEntryManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCacheEntryManifest) -> None:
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

    def list(self) -> list[DefaultCacheEntryManifest]:
        out: list[DefaultCacheEntryManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cache_entry_manifest_store() -> DefaultCacheEntryManifestStore:
    return MemoryDefaultCacheEntryManifestStore(items={}, order=[])


@dataclass
class CachedDefaultCacheEntryManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCacheEntryManifestStore
    entries: dict[str, DefaultCacheEntryManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCacheEntryManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCacheEntryManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCacheEntryManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCacheEntryManifest]:
        return self.inner.list()


def new_cached_default_cache_entry_manifest_store(
    inner: MemoryDefaultCacheEntryManifestStore,
    ttl: int,
    clock: Clock,
) -> DefaultCacheEntryManifestStore:
    return CachedDefaultCacheEntryManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCacheEntryManifestQuery:
    """Selects default cache entry manifests. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCacheEntryManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCacheEntryManifest]) -> list[DefaultCacheEntryManifest]:
        matched: list[DefaultCacheEntryManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cache_entry_manifests(
    store: DefaultCacheEntryManifestStore,
    query: DefaultCacheEntryManifestQuery,
) -> list[DefaultCacheEntryManifest]:
    return query.apply(store.list())


class DefaultCacheEntryManifestStep(Protocol):
    """One step of the default cache entry manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCacheEntryManifest, value: float) -> float: ...


@dataclass
class FlaggedDefaultCacheEntryManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCacheEntryManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCacheEntryManifestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: DefaultCacheEntryManifest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class PercentDefaultCacheEntryManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCacheEntryManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCacheEntryManifestEngine:
    """Runs the default cache entry manifest steps in order and keeps a trace of each."""

    steps: list[DefaultCacheEntryManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultCacheEntryManifest) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[DefaultCacheEntryManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_cache_entry_manifest_engine(flags: Registry) -> DefaultCacheEntryManifestEngine:
    return DefaultCacheEntryManifestEngine(
        steps=[FlaggedDefaultCacheEntryManifestAdjuster(flags=flags, flag="default-cache-entry-manifest-default", percent=-7.1), DefaultCacheEntryManifestMarginOffsetAdjuster(weight=1.72), PercentDefaultCacheEntryManifestAdjuster(percent=-21.7)],
        trace=[],
        floor=0.9,
        ceiling=20455.5,
    )


@dataclass
class DefaultCacheEntryManifestReport:
    """Totals of default cache entry manifests by unit."""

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


def build_default_cache_entry_manifest_report(
    title: str,
    items: list[DefaultCacheEntryManifest],
    clock: Clock,
) -> DefaultCacheEntryManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultCacheEntryManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_cache_entry_manifest_code(code: str) -> str:
    """Puts a default cache entry manifest code in its canonical DCEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCEM-"):
        return clean
    return f"DCEM-{clean.replace(' ', '-')}"


def probe_default_cache_entry_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cache-entry-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_cache_entry_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
