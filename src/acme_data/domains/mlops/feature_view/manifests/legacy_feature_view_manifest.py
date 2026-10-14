"""Legacy feature view manifests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyFeatureViewManifestStatus(StrEnum):
    """Where a legacy feature view manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyFeatureViewManifest:
    """One legacy feature view manifest, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    category: str
    retries: int
    visible: bool
    notes: str
    status: LegacyFeatureViewManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewManifestStatus) -> bool:
        match self.status:
            case LegacyFeatureViewManifestStatus.NEW:
                match next_:
                    case LegacyFeatureViewManifestStatus.QUEUED | LegacyFeatureViewManifestStatus.RUNNING:
                        return True
                return False
            case LegacyFeatureViewManifestStatus.QUEUED:
                match next_:
                    case LegacyFeatureViewManifestStatus.RUNNING:
                        return True
                return False
            case LegacyFeatureViewManifestStatus.RUNNING:
                return next_ == LegacyFeatureViewManifestStatus.FAILED
            case LegacyFeatureViewManifestStatus.DONE:
                match next_:
                    case LegacyFeatureViewManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyFeatureViewManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy feature view manifest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> LegacyFeatureViewManifest:
        return LegacyFeatureViewManifest(
            code=self.code,
            title=self.title,
            phone=self.phone,
            category=self.category,
            retries=self.retries,
            visible=self.visible,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_feature_view_manifest(code: str, title: str) -> LegacyFeatureViewManifest:
    """Starts a legacy feature view manifest in status new."""
    return LegacyFeatureViewManifest(
        code=code,
        title=title,
        phone="",
        category="",
        retries=0,
        visible=False,
        notes="",
        status=LegacyFeatureViewManifestStatus.NEW,
    )


class LegacyFeatureViewManifestStore(Protocol):
    """Keeps legacy feature view manifests by code."""

    def find(self, code: str) -> LegacyFeatureViewManifest | None: ...

    def save(self, item: LegacyFeatureViewManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyFeatureViewManifest]: ...


@dataclass
class MemoryLegacyFeatureViewManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyFeatureViewManifest]
    order: list[str]

    def find(self, code: str) -> LegacyFeatureViewManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyFeatureViewManifest) -> None:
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

    def list(self) -> list[LegacyFeatureViewManifest]:
        out: list[LegacyFeatureViewManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_feature_view_manifest_store() -> LegacyFeatureViewManifestStore:
    return MemoryLegacyFeatureViewManifestStore(items={}, order=[])


@dataclass
class CachedLegacyFeatureViewManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyFeatureViewManifestStore
    entries: dict[str, LegacyFeatureViewManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyFeatureViewManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyFeatureViewManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyFeatureViewManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyFeatureViewManifest]:
        return self.inner.list()


def new_cached_legacy_feature_view_manifest_store(
    inner: MemoryLegacyFeatureViewManifestStore,
    ttl: int,
    clock: Clock,
) -> LegacyFeatureViewManifestStore:
    return CachedLegacyFeatureViewManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyFeatureViewManifestQuery:
    """Selects legacy feature view manifests. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyFeatureViewManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyFeatureViewManifest]) -> list[LegacyFeatureViewManifest]:
        matched: list[LegacyFeatureViewManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_feature_view_manifests(
    store: LegacyFeatureViewManifestStore,
    query: LegacyFeatureViewManifestQuery,
) -> list[LegacyFeatureViewManifest]:
    return query.apply(store.list())


class LegacyFeatureViewManifestModifier(Protocol):
    """One step of the legacy feature view manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyFeatureViewManifest, value: float) -> float: ...


@dataclass
class TieredLegacyFeatureViewManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyFeatureViewManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyFeatureViewManifestRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: LegacyFeatureViewManifest, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedLegacyFeatureViewManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyFeatureViewManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryLegacyFeatureViewManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyFeatureViewManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyFeatureViewManifestEngine:
    """Runs the legacy feature view manifest steps in order and keeps a trace of each."""

    steps: list[LegacyFeatureViewManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyFeatureViewManifest) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LegacyFeatureViewManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_feature_view_manifest_engine(flags: Registry) -> LegacyFeatureViewManifestEngine:
    return LegacyFeatureViewManifestEngine(
        steps=[TieredLegacyFeatureViewManifestAdjuster(bounds=[188.0, 660.0, 6738.0, 9433.0], rates=[0.98, 1.0, 1.09, 0.98]), LegacyFeatureViewManifestRetriesOffsetAdjuster(weight=1.94), FlaggedLegacyFeatureViewManifestAdjuster(flags=flags, flag="legacy-feature-view-manifest-lenient", percent=3.1), CategoryLegacyFeatureViewManifestAdjuster(factors={"west": 0.71, "south": 0.75})],
        trace=[],
        floor=1.1,
        ceiling=11732.5,
    )


@dataclass
class LegacyFeatureViewManifestReport:
    """Totals of legacy feature view manifests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_feature_view_manifest_report(
    title: str,
    items: list[LegacyFeatureViewManifest],
    clock: Clock,
) -> LegacyFeatureViewManifestReport:
    groups: dict[str, list[LegacyFeatureViewManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyFeatureViewManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyFeatureViewManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_feature_view_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_legacy_feature_view_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-feature-view-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_feature_view_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_feature_view_manifest_code(code: str) -> str:
    """Puts a legacy feature view manifest code in its canonical LFVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LFVM-"):
        return clean
    return f"LFVM-{clean.replace(' ', '-')}"
