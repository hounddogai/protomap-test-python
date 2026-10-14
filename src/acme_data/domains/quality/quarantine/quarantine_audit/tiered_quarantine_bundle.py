"""Tiered quarantine bundles: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredQuarantineBundleStatus(StrEnum):
    """Where a tiered quarantine bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredQuarantineBundle:
    """A tiered quarantine bundle. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    country: str
    title: str
    bytes_scanned: int
    unit: str
    status: TieredQuarantineBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQuarantineBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredQuarantineBundleStatus) -> bool:
        match self.status:
            case TieredQuarantineBundleStatus.REQUESTED:
                return next_ == TieredQuarantineBundleStatus.GRANTED or next_ == TieredQuarantineBundleStatus.REVOKED
            case TieredQuarantineBundleStatus.GRANTED:
                return next_ == TieredQuarantineBundleStatus.REVOKED or next_ == TieredQuarantineBundleStatus.EXPIRED
            case TieredQuarantineBundleStatus.REVOKED:
                match next_:
                    case TieredQuarantineBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQuarantineBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered quarantine bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(self.ratio + float(self.bytes_scanned), 2)

    def copy(self) -> TieredQuarantineBundle:
        return TieredQuarantineBundle(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            country=self.country,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_quarantine_bundle(code: str, name: str) -> TieredQuarantineBundle:
    """Starts a tiered quarantine bundle in status requested."""
    return TieredQuarantineBundle(
        code=code,
        name=name,
        ratio=0.0,
        country="",
        title="",
        bytes_scanned=0,
        unit="",
        status=TieredQuarantineBundleStatus.REQUESTED,
    )


class TieredQuarantineBundleStore(Protocol):
    """Keeps tiered quarantine bundles by code."""

    def find(self, code: str) -> TieredQuarantineBundle | None: ...

    def save(self, item: TieredQuarantineBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQuarantineBundle]: ...


@dataclass
class MemoryTieredQuarantineBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQuarantineBundle]
    order: list[str]

    def find(self, code: str) -> TieredQuarantineBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQuarantineBundle) -> None:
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

    def list(self) -> list[TieredQuarantineBundle]:
        out: list[TieredQuarantineBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_quarantine_bundle_store() -> TieredQuarantineBundleStore:
    return MemoryTieredQuarantineBundleStore(items={}, order=[])


@dataclass
class CachedTieredQuarantineBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQuarantineBundleStore
    entries: dict[str, TieredQuarantineBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQuarantineBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQuarantineBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQuarantineBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQuarantineBundle]:
        return self.inner.list()


def new_cached_tiered_quarantine_bundle_store(
    inner: MemoryTieredQuarantineBundleStore,
    ttl: int,
    clock: Clock,
) -> TieredQuarantineBundleStore:
    return CachedTieredQuarantineBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQuarantineBundleQuery:
    """Selects tiered quarantine bundles. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQuarantineBundle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQuarantineBundle]) -> list[TieredQuarantineBundle]:
        matched: list[TieredQuarantineBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_quarantine_bundles(
    store: TieredQuarantineBundleStore,
    query: TieredQuarantineBundleQuery,
) -> list[TieredQuarantineBundle]:
    return query.apply(store.list())


class TieredQuarantineBundleStep(Protocol):
    """One step of the tiered quarantine bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQuarantineBundle, value: float) -> float: ...


@dataclass
class CountryTieredQuarantineBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TieredQuarantineBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredQuarantineBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredQuarantineBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredQuarantineBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQuarantineBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredQuarantineBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredQuarantineBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredQuarantineBundleBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: TieredQuarantineBundle, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredQuarantineBundleEngine:
    """Runs the tiered quarantine bundle steps in order and keeps a trace of each."""

    steps: list[TieredQuarantineBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredQuarantineBundle) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredQuarantineBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_quarantine_bundle_engine() -> TieredQuarantineBundleEngine:
    return TieredQuarantineBundleEngine(
        steps=[CountryTieredQuarantineBundleAdjuster(factors={"central": 1.22, "north": 1.36}), MinimumTieredQuarantineBundleAdjuster(minimum=26.7), PercentTieredQuarantineBundleAdjuster(percent=18.7), TieredTieredQuarantineBundleAdjuster(bounds=[5002.0, 6355.0], rates=[1.16, 0.84]), TieredQuarantineBundleBytesScannedOffsetAdjuster(weight=0.83)],
        trace=[],
        floor=0.2,
        ceiling=12367.8,
    )


@dataclass
class TieredQuarantineBundleReport:
    """Totals of tiered quarantine bundles by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_quarantine_bundle_report(
    title: str,
    items: list[TieredQuarantineBundle],
    clock: Clock,
) -> TieredQuarantineBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredQuarantineBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_quarantine_bundle(score: float) -> str:
    """Names the band a tiered quarantine bundle score falls in."""
    if score < 22.8:
        return "ok"
    if score < 28.8:
        return "low"
    return "watch"


def probe_tiered_quarantine_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-quarantine-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_quarantine_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_quarantine_bundle_code(code: str) -> str:
    """Puts a tiered quarantine bundle code in its canonical TQB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQB-"):
        return clean
    return f"TQB-{clean.replace(' ', '-')}"
