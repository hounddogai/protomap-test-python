"""Storage tier variances: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.estimate.regional_chargeback_preference import (
    RegionalChargebackPreference,
    classify_regional_chargeback_preference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierVarianceStatus(StrEnum):
    """Where a storage tier variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierVariance:
    """One storage tier variance, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    duration_minutes: int
    bytes_scanned: int
    unit: str
    minimum: float
    status: StorageTierVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierVarianceStatus) -> bool:
        match self.status:
            case StorageTierVarianceStatus.NEW:
                return next_ == StorageTierVarianceStatus.QUEUED or next_ == StorageTierVarianceStatus.DONE
            case StorageTierVarianceStatus.QUEUED:
                return next_ == StorageTierVarianceStatus.FAILED
            case StorageTierVarianceStatus.RUNNING:
                match next_:
                    case StorageTierVarianceStatus.FAILED:
                        return True
                return False
            case StorageTierVarianceStatus.DONE:
                return next_ == StorageTierVarianceStatus.FAILED
        return False

    def move_to(self, next_: StorageTierVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) * float(self.watermark), 2)

    def copy(self) -> StorageTierVariance:
        return StorageTierVariance(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            duration_minutes=self.duration_minutes,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_storage_tier_variance(code: str, label: str) -> StorageTierVariance:
    """Starts a storage tier variance in status new."""
    return StorageTierVariance(
        code=code,
        label=label,
        watermark=0,
        duration_minutes=0,
        bytes_scanned=0,
        unit="",
        minimum=0.0,
        status=StorageTierVarianceStatus.NEW,
    )


class StorageTierVarianceRule(Protocol):
    """A rule a storage tier variance must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierVariance) -> list[str]: ...


@dataclass
class StorageTierVarianceCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierVarianceAllowedUnitRule:
    allowed: list[str]

    def check(self, item: StorageTierVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is below minimum"]
        return []


@dataclass
class StorageTierVarianceRequiredCodeRule:
    message: str

    def check(self, item: StorageTierVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierVarianceValidator:
    """Runs every rule of a storage tier variance."""

    rules: list[StorageTierVarianceRule]

    def validate(self, item: StorageTierVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_variance_validator() -> StorageTierVarianceValidator:
    return StorageTierVarianceValidator(
        rules=[StorageTierVarianceCodeLengthRule(max_length=32), StorageTierVarianceAllowedUnitRule(allowed=["tiered", "tiered"]), StorageTierVarianceRequiredCodeRule(message="storage tier variance needs a value")],
    )


class StorageTierVarianceStore(Protocol):
    """Keeps storage tier variances by code."""

    def find(self, code: str) -> StorageTierVariance | None: ...

    def save(self, item: StorageTierVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierVariance]: ...


@dataclass
class MemoryStorageTierVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierVariance]
    order: list[str]

    def find(self, code: str) -> StorageTierVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierVariance) -> None:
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

    def list(self) -> list[StorageTierVariance]:
        out: list[StorageTierVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_variance_store() -> StorageTierVarianceStore:
    return MemoryStorageTierVarianceStore(items={}, order=[])


@dataclass
class CachedStorageTierVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierVarianceStore
    entries: dict[str, StorageTierVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierVariance]:
        return self.inner.list()


def new_cached_storage_tier_variance_store(
    inner: MemoryStorageTierVarianceStore,
    ttl: int,
    clock: Clock,
) -> StorageTierVarianceStore:
    return CachedStorageTierVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierVarianceQuery:
    """Selects storage tier variances. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierVariance) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierVariance]) -> list[StorageTierVariance]:
        matched: list[StorageTierVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_variances(
    store: StorageTierVarianceStore,
    query: StorageTierVarianceQuery,
) -> list[StorageTierVariance]:
    return query.apply(store.list())


class StorageTierVarianceFactor(Protocol):
    """One step of the storage tier variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierVariance, value: float) -> float: ...


@dataclass
class FlaggedStorageTierVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierVarianceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: StorageTierVariance, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapStorageTierVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierVarianceEngine:
    """Runs the storage tier variance steps in order and keeps a trace of each."""

    steps: list[StorageTierVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierVariance) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_variance_engine(flags: Registry) -> StorageTierVarianceEngine:
    return StorageTierVarianceEngine(
        steps=[FlaggedStorageTierVarianceAdjuster(flags=flags, flag="storage-tier-variance-global", percent=-9.8), MinimumStorageTierVarianceAdjuster(minimum=35.9), StorageTierVarianceBytesScannedOffsetAdjuster(weight=0.21), CapStorageTierVarianceAdjuster(cap=45561.0)],
        trace=[],
        floor=3.5,
        ceiling=61648.3,
    )


@dataclass
class StorageTierVarianceView:
    """How screens and exports show a storage tier variance."""

    code_text: str
    label_text: str
    watermark: str
    duration_minutes: str
    bytes_scanned: str
    unit_text: str
    minimum_text: str
    status_label: str


def to_storage_tier_variance_view(item: StorageTierVariance) -> StorageTierVarianceView:
    return StorageTierVarianceView(
        code_text=item.code,
        label_text=item.label,
        watermark=str(item.watermark),
        duration_minutes=str(item.duration_minutes),
        bytes_scanned=str(item.bytes_scanned),
        unit_text=item.unit,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_variance_views(items: list[StorageTierVariance]) -> list[StorageTierVarianceView]:
    views: list[StorageTierVarianceView] = []
    for item in items:
        views.append(to_storage_tier_variance_view(item))
    return views


def sum_storage_tier_variance_view(view: StorageTierVarianceView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_watermark) + float(parsed_duration_minutes) + float(parsed_bytes_scanned)


@dataclass
class StorageTierVarianceReport:
    """Totals of storage tier variances by unit."""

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


def build_storage_tier_variance_report(
    title: str,
    items: list[StorageTierVariance],
    clock: Clock,
) -> StorageTierVarianceReport:
    groups: dict[str, list[StorageTierVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return StorageTierVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def storage_tier_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89315.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89315.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_storage_tier_variance_code(code: str) -> str:
    """Puts a storage tier variance code in its canonical STV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STV-"):
        return clean
    return f"STV-{clean.replace(' ', '-')}"


def storage_tier_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_storage_tier_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_regional_chargeback_preferences_for_variance(
    items: list[RegionalChargebackPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_storage_tier_variances_from_preference(
    items: list[RegionalChargebackPreference],
) -> list[StorageTierVariance]:
    out: list[StorageTierVariance] = []
    for item in items:
        derived = new_storage_tier_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_storage_tier_variance(item: StorageTierVariance) -> str:
    return classify_regional_chargeback_preference(item.projected_total())
