"""Fallback variant profiles: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackVariantProfileStatus(StrEnum):
    """Where a fallback variant profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackVariantProfile:
    """A fallback variant profile as the variant team keeps it."""

    code: str
    label: str
    floor_value: float
    row_count: int
    unit: str
    watermark: int
    locale: str
    contact_email: str
    job_id: str
    status: FallbackVariantProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantProfileStatus) -> bool:
        match self.status:
            case FallbackVariantProfileStatus.PLANNED:
                return next_ == FallbackVariantProfileStatus.IN_PROGRESS
            case FallbackVariantProfileStatus.SCHEDULED:
                match next_:
                    case FallbackVariantProfileStatus.IN_PROGRESS | FallbackVariantProfileStatus.CANCELLED:
                        return True
                return False
            case FallbackVariantProfileStatus.IN_PROGRESS:
                return next_ == FallbackVariantProfileStatus.COMPLETED or next_ == FallbackVariantProfileStatus.CANCELLED
            case FallbackVariantProfileStatus.COMPLETED:
                match next_:
                    case FallbackVariantProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackVariantProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_volume(self) -> float:
        return round(self.floor_value * float(self.watermark), 2)

    def copy(self) -> FallbackVariantProfile:
        return FallbackVariantProfile(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            row_count=self.row_count,
            unit=self.unit,
            watermark=self.watermark,
            locale=self.locale,
            contact_email=self.contact_email,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_variant_profile(code: str, label: str) -> FallbackVariantProfile:
    """Starts a fallback variant profile in status planned."""
    return FallbackVariantProfile(
        code=code,
        label=label,
        floor_value=0.0,
        row_count=0,
        unit="",
        watermark=0,
        locale="",
        contact_email="",
        job_id="",
        status=FallbackVariantProfileStatus.PLANNED,
    )


class FallbackVariantProfileStore(Protocol):
    """Keeps fallback variant profiles by code."""

    def find(self, code: str) -> FallbackVariantProfile | None: ...

    def save(self, item: FallbackVariantProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackVariantProfile]: ...


@dataclass
class MemoryFallbackVariantProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackVariantProfile]
    order: list[str]

    def find(self, code: str) -> FallbackVariantProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackVariantProfile) -> None:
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

    def list(self) -> list[FallbackVariantProfile]:
        out: list[FallbackVariantProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_variant_profile_store() -> FallbackVariantProfileStore:
    return MemoryFallbackVariantProfileStore(items={}, order=[])


@dataclass
class CachedFallbackVariantProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackVariantProfileStore
    entries: dict[str, FallbackVariantProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackVariantProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackVariantProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackVariantProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackVariantProfile]:
        return self.inner.list()


def new_cached_fallback_variant_profile_store(
    inner: MemoryFallbackVariantProfileStore,
    ttl: int,
    clock: Clock,
) -> FallbackVariantProfileStore:
    return CachedFallbackVariantProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackVariantProfileQuery:
    """Selects fallback variant profiles. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackVariantProfile) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackVariantProfile]) -> list[FallbackVariantProfile]:
        matched: list[FallbackVariantProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_variant_profiles(
    store: FallbackVariantProfileStore,
    query: FallbackVariantProfileQuery,
) -> list[FallbackVariantProfile]:
    return query.apply(store.list())


class FallbackVariantProfileFactor(Protocol):
    """One step of the fallback variant profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackVariantProfile, value: float) -> float: ...


@dataclass
class CapFallbackVariantProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackVariantProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackVariantProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackVariantProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackVariantProfileFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: FallbackVariantProfile, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FallbackVariantProfileEngine:
    """Runs the fallback variant profile steps in order and keeps a trace of each."""

    steps: list[FallbackVariantProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackVariantProfile) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[FallbackVariantProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_variant_profile_engine(flags: Registry) -> FallbackVariantProfileEngine:
    return FallbackVariantProfileEngine(
        steps=[CapFallbackVariantProfileAdjuster(cap=3815.0), FlaggedFallbackVariantProfileAdjuster(flags=flags, flag="fallback-variant-profile-weighted", percent=-7.9), FallbackVariantProfileFloorValueOffsetAdjuster(weight=0.83)],
        trace=[],
        floor=1.9,
        ceiling=32173.3,
    )


@dataclass
class FallbackVariantProfileView:
    """How screens and exports show a fallback variant profile."""

    code: str
    label: str
    floor_value: str
    row_count: str
    unit_text: str
    watermark: str
    locale: str
    contact_email_text: str
    job_id: str
    status_label: str


def to_fallback_variant_profile_view(item: FallbackVariantProfile) -> FallbackVariantProfileView:
    return FallbackVariantProfileView(
        code=item.code,
        label=truncate(item.label, 40),
        floor_value=format(item.floor_value, ".2f"),
        row_count=str(item.row_count),
        unit_text=item.unit,
        watermark=str(item.watermark),
        locale=item.locale,
        contact_email_text=item.contact_email,
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_variant_profile_views(items: list[FallbackVariantProfile]) -> list[FallbackVariantProfileView]:
    views: list[FallbackVariantProfileView] = []
    for item in items:
        views.append(to_fallback_variant_profile_view(item))
    return views


def sum_fallback_variant_profile_view(view: FallbackVariantProfileView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_row_count = int(view.row_count)
    parsed_watermark = int(view.watermark)
    return parsed_floor_value + float(parsed_row_count) + float(parsed_watermark)


@dataclass
class FallbackVariantProfileReport:
    """Totals of fallback variant profiles by unit."""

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


def build_fallback_variant_profile_report(
    title: str,
    items: list[FallbackVariantProfile],
    clock: Clock,
) -> FallbackVariantProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackVariantProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_variant_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_fallback_variant_profile(score: float) -> str:
    """Names the band a fallback variant profile score falls in."""
    if score < 44.9:
        return "critical"
    if score < 53.5:
        return "minimal"
    if score < 63.2:
        return "medium"
    return "ok"


def fallback_variant_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_fallback_variant_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-variant-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
