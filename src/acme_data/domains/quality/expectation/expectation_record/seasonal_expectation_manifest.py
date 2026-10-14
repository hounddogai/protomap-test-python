"""Seasonal expectation manifests: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.exception.default_incident_slot import DefaultIncidentSlot
from acme_data.domains.quality.incident.exception.seasonal_incident_exception import (
    seasonal_incident_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalExpectationManifestStatus(StrEnum):
    """Where a seasonal expectation manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalExpectationManifest:
    """A seasonal expectation manifest as the expectation team keeps it."""

    code: str
    label: str
    currency: str
    sequence: int
    phone: str
    threshold: float
    quantity: int
    status: SeasonalExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExpectationManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExpectationManifestStatus) -> bool:
        match self.status:
            case SeasonalExpectationManifestStatus.REQUESTED:
                match next_:
                    case SeasonalExpectationManifestStatus.GRANTED | SeasonalExpectationManifestStatus.EXPIRED:
                        return True
                return False
            case SeasonalExpectationManifestStatus.GRANTED:
                return next_ == SeasonalExpectationManifestStatus.REVOKED
            case SeasonalExpectationManifestStatus.REVOKED:
                match next_:
                    case SeasonalExpectationManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) + self.threshold, 2)

    def copy(self) -> SeasonalExpectationManifest:
        return SeasonalExpectationManifest(
            code=self.code,
            label=self.label,
            currency=self.currency,
            sequence=self.sequence,
            phone=self.phone,
            threshold=self.threshold,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_expectation_manifest(code: str, label: str) -> SeasonalExpectationManifest:
    """Starts a seasonal expectation manifest in status requested."""
    return SeasonalExpectationManifest(
        code=code,
        label=label,
        currency="",
        sequence=0,
        phone="",
        threshold=0.0,
        quantity=0,
        status=SeasonalExpectationManifestStatus.REQUESTED,
    )


class SeasonalExpectationManifestStore(Protocol):
    """Keeps seasonal expectation manifests by code."""

    def find(self, code: str) -> SeasonalExpectationManifest | None: ...

    def save(self, item: SeasonalExpectationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExpectationManifest]: ...


@dataclass
class MemorySeasonalExpectationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExpectationManifest]
    order: list[str]

    def find(self, code: str) -> SeasonalExpectationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExpectationManifest) -> None:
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

    def list(self) -> list[SeasonalExpectationManifest]:
        out: list[SeasonalExpectationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_expectation_manifest_store() -> SeasonalExpectationManifestStore:
    return MemorySeasonalExpectationManifestStore(items={}, order=[])


@dataclass
class CachedSeasonalExpectationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExpectationManifestStore
    entries: dict[str, SeasonalExpectationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExpectationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExpectationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExpectationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExpectationManifest]:
        return self.inner.list()


def new_cached_seasonal_expectation_manifest_store(
    inner: MemorySeasonalExpectationManifestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExpectationManifestStore:
    return CachedSeasonalExpectationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExpectationManifestQuery:
    """Selects seasonal expectation manifests. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExpectationManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExpectationManifest]) -> list[SeasonalExpectationManifest]:
        matched: list[SeasonalExpectationManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_expectation_manifests(
    store: SeasonalExpectationManifestStore,
    query: SeasonalExpectationManifestQuery,
) -> list[SeasonalExpectationManifest]:
    return query.apply(store.list())


class SeasonalExpectationManifestStep(Protocol):
    """One step of the seasonal expectation manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float: ...


@dataclass
class RoundingSeasonalExpectationManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSeasonalExpectationManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExpectationManifestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class LabelSeasonalExpectationManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalExpectationManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalExpectationManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExpectationManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalExpectationManifestEngine:
    """Runs the seasonal expectation manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalExpectationManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalExpectationManifest) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExpectationManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_expectation_manifest_engine(flags: Registry) -> SeasonalExpectationManifestEngine:
    return SeasonalExpectationManifestEngine(
        steps=[RoundingSeasonalExpectationManifestAdjuster(step=0.5), FlaggedSeasonalExpectationManifestAdjuster(flags=flags, flag="seasonal-expectation-manifest-default", percent=3.0), SeasonalExpectationManifestThresholdOffsetAdjuster(weight=1.33), LabelSeasonalExpectationManifestAdjuster(factors={"west": 0.78}), MinimumSeasonalExpectationManifestAdjuster(minimum=12.3), TieredSeasonalExpectationManifestAdjuster(bounds=[1024.0, 7711.0], rates=[0.87, 1.01])],
        trace=[],
        floor=4.8,
        ceiling=3313.0,
    )


@dataclass
class SeasonalExpectationManifestView:
    """How screens and exports show a seasonal expectation manifest."""

    code_text: str
    label_text: str
    currency: str
    sequence: str
    phone: str
    threshold_text: str
    quantity_text: str
    status_label: str


def to_seasonal_expectation_manifest_view(item: SeasonalExpectationManifest) -> SeasonalExpectationManifestView:
    return SeasonalExpectationManifestView(
        code_text=item.code,
        label_text=item.label,
        currency=truncate(item.currency, 80),
        sequence=str(item.sequence),
        phone=item.phone,
        threshold_text=format(item.threshold, ".2f"),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_expectation_manifest_views(
    items: list[SeasonalExpectationManifest],
) -> list[SeasonalExpectationManifestView]:
    views: list[SeasonalExpectationManifestView] = []
    for item in items:
        views.append(to_seasonal_expectation_manifest_view(item))
    return views


def sum_seasonal_expectation_manifest_view(view: SeasonalExpectationManifestView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_threshold = float(view.threshold_text)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_sequence) + parsed_threshold + float(parsed_quantity)


@dataclass
class SeasonalExpectationManifestReport:
    """Totals of seasonal expectation manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_seasonal_expectation_manifest_report(
    title: str,
    items: list[SeasonalExpectationManifest],
    clock: Clock,
) -> SeasonalExpectationManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalExpectationManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_expectation_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_seasonal_expectation_manifest_code(code: str) -> str:
    """Puts a seasonal expectation manifest code in its canonical SEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEM-"):
        return clean
    return f"SEM-{clean.replace(' ', '-')}"


def probe_seasonal_expectation_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-expectation-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_incident_slots_for_manifest(items: list[DefaultIncidentSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_expectation_manifests_from_slot(
    items: list[DefaultIncidentSlot],
) -> list[SeasonalExpectationManifest]:
    out: list[SeasonalExpectationManifest] = []
    for item in items:
        derived = new_seasonal_expectation_manifest(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_seasonal_expectation_manifest(item: SeasonalExpectationManifest) -> str:
    return seasonal_incident_exception_bucket(item.effective_exposure())
