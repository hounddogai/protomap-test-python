"""Global quarantine bundles: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalQuarantineBundleStatus(StrEnum):
    """Where a global quarantine bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalQuarantineBundle:
    """A global quarantine bundle as the quarantine team keeps it."""

    code: str
    label: str
    visible: bool
    version: int
    drift: float
    bytes_scanned: int
    revision: int
    owner_id: str
    schema_version: int
    updated_at: int
    status: GlobalQuarantineBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQuarantineBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalQuarantineBundleStatus) -> bool:
        match self.status:
            case GlobalQuarantineBundleStatus.PLANNED:
                match next_:
                    case GlobalQuarantineBundleStatus.COMPLETED | GlobalQuarantineBundleStatus.CANCELLED:
                        return True
                return False
            case GlobalQuarantineBundleStatus.SCHEDULED:
                match next_:
                    case GlobalQuarantineBundleStatus.CANCELLED:
                        return True
                return False
            case GlobalQuarantineBundleStatus.IN_PROGRESS:
                match next_:
                    case GlobalQuarantineBundleStatus.CANCELLED:
                        return True
                return False
            case GlobalQuarantineBundleStatus.COMPLETED:
                return next_ == GlobalQuarantineBundleStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalQuarantineBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global quarantine bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.drift + float(self.schema_version), 2)

    def copy(self) -> GlobalQuarantineBundle:
        return GlobalQuarantineBundle(
            code=self.code,
            label=self.label,
            visible=self.visible,
            version=self.version,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_quarantine_bundle(code: str, label: str) -> GlobalQuarantineBundle:
    """Starts a global quarantine bundle in status planned."""
    return GlobalQuarantineBundle(
        code=code,
        label=label,
        visible=False,
        version=0,
        drift=0.0,
        bytes_scanned=0,
        revision=0,
        owner_id="",
        schema_version=0,
        updated_at=0,
        status=GlobalQuarantineBundleStatus.PLANNED,
    )


class GlobalQuarantineBundleRule(Protocol):
    """A rule a global quarantine bundle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQuarantineBundle) -> list[str]: ...


@dataclass
class GlobalQuarantineBundleVisibleGuardRule:
    limit: int

    def check(self, item: GlobalQuarantineBundle) -> list[str]:
        if item.visible and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlobalQuarantineBundleRequiredLabelRule:
    message: str

    def check(self, item: GlobalQuarantineBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalQuarantineBundleDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalQuarantineBundle) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalQuarantineBundleValidator:
    """Runs every rule of a global quarantine bundle."""

    rules: list[GlobalQuarantineBundleRule]

    def validate(self, item: GlobalQuarantineBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQuarantineBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQuarantineBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_quarantine_bundle_validator() -> GlobalQuarantineBundleValidator:
    return GlobalQuarantineBundleValidator(
        rules=[GlobalQuarantineBundleVisibleGuardRule(limit=86400), GlobalQuarantineBundleRequiredLabelRule(message="global quarantine bundle needs this field"), GlobalQuarantineBundleDriftRangeRule(min=0.3, max=2427.4)],
    )


class GlobalQuarantineBundleStore(Protocol):
    """Keeps global quarantine bundles by code."""

    def find(self, code: str) -> GlobalQuarantineBundle | None: ...

    def save(self, item: GlobalQuarantineBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQuarantineBundle]: ...


@dataclass
class MemoryGlobalQuarantineBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQuarantineBundle]
    order: list[str]

    def find(self, code: str) -> GlobalQuarantineBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQuarantineBundle) -> None:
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

    def list(self) -> list[GlobalQuarantineBundle]:
        out: list[GlobalQuarantineBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_quarantine_bundle_store() -> GlobalQuarantineBundleStore:
    return MemoryGlobalQuarantineBundleStore(items={}, order=[])


@dataclass
class CachedGlobalQuarantineBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQuarantineBundleStore
    entries: dict[str, GlobalQuarantineBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQuarantineBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQuarantineBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQuarantineBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQuarantineBundle]:
        return self.inner.list()


def new_cached_global_quarantine_bundle_store(
    inner: MemoryGlobalQuarantineBundleStore,
    ttl: int,
    clock: Clock,
) -> GlobalQuarantineBundleStore:
    return CachedGlobalQuarantineBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQuarantineBundleQuery:
    """Selects global quarantine bundles. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQuarantineBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQuarantineBundle]) -> list[GlobalQuarantineBundle]:
        matched: list[GlobalQuarantineBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_quarantine_bundles(
    store: GlobalQuarantineBundleStore,
    query: GlobalQuarantineBundleQuery,
) -> list[GlobalQuarantineBundle]:
    return query.apply(store.list())


class GlobalQuarantineBundleStep(Protocol):
    """One step of the global quarantine bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQuarantineBundle, value: float) -> float: ...


@dataclass
class CapGlobalQuarantineBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQuarantineBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalQuarantineBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalQuarantineBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelGlobalQuarantineBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalQuarantineBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalQuarantineBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalQuarantineBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalQuarantineBundleEngine:
    """Runs the global quarantine bundle steps in order and keeps a trace of each."""

    steps: list[GlobalQuarantineBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalQuarantineBundle) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalQuarantineBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_quarantine_bundle_engine() -> GlobalQuarantineBundleEngine:
    return GlobalQuarantineBundleEngine(
        steps=[CapGlobalQuarantineBundleAdjuster(cap=16883.0), TieredGlobalQuarantineBundleAdjuster(bounds=[2781.0, 3916.0, 7204.0, 7464.0], rates=[0.96, 1.19, 1.06, 0.96]), LabelGlobalQuarantineBundleAdjuster(factors={"south": 1.09, "east": 0.96, "north": 1.36}), PercentGlobalQuarantineBundleAdjuster(percent=22.7)],
        trace=[],
        floor=4.1,
        ceiling=27064.3,
    )


@dataclass
class GlobalQuarantineBundleView:
    """How screens and exports show a global quarantine bundle."""

    code: str
    label: str
    visible_text: str
    version: str
    drift: str
    bytes_scanned: str
    revision: str
    owner_id_text: str
    schema_version: str
    updated_at: str
    status_label: str


def to_global_quarantine_bundle_view(item: GlobalQuarantineBundle) -> GlobalQuarantineBundleView:
    return GlobalQuarantineBundleView(
        code=item.code,
        label=truncate(item.label, 80),
        visible_text=f"{item.visible}",
        version=str(item.version),
        drift=format(item.drift, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        revision=str(item.revision),
        owner_id_text=item.owner_id,
        schema_version=str(item.schema_version),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_quarantine_bundle_views(items: list[GlobalQuarantineBundle]) -> list[GlobalQuarantineBundleView]:
    views: list[GlobalQuarantineBundleView] = []
    for item in items:
        views.append(to_global_quarantine_bundle_view(item))
    return views


def sum_global_quarantine_bundle_view(view: GlobalQuarantineBundleView) -> float:
    parsed_version = int(view.version)
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_version) + parsed_drift + float(parsed_bytes_scanned)


@dataclass
class GlobalQuarantineBundleReport:
    """Totals of global quarantine bundles by label."""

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


def build_global_quarantine_bundle_report(
    title: str,
    items: list[GlobalQuarantineBundle],
    clock: Clock,
) -> GlobalQuarantineBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalQuarantineBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_quarantine_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_global_quarantine_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_global_quarantine_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-quarantine-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
