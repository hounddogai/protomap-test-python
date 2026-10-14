"""Seasonal certification overrides: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalCertificationOverrideStatus(StrEnum):
    """Where a seasonal certification override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalCertificationOverride:
    """A seasonal certification override. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    feature_name: str
    visible: bool
    row_count: int
    null_ratio: float
    owner_team: str
    budget: float
    bytes_scanned: int
    channel: str
    status: SeasonalCertificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCertificationOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCertificationOverrideStatus) -> bool:
        match self.status:
            case SeasonalCertificationOverrideStatus.IDLE:
                return next_ == SeasonalCertificationOverrideStatus.DRAINING or next_ == SeasonalCertificationOverrideStatus.STOPPED
            case SeasonalCertificationOverrideStatus.WARMING:
                match next_:
                    case SeasonalCertificationOverrideStatus.DRAINING:
                        return True
                return False
            case SeasonalCertificationOverrideStatus.READY:
                return next_ == SeasonalCertificationOverrideStatus.STOPPED
            case SeasonalCertificationOverrideStatus.DRAINING:
                return next_ == SeasonalCertificationOverrideStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalCertificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal certification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal certification override'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.null_ratio * float(self.bytes_scanned), 2)

    def copy(self) -> SeasonalCertificationOverride:
        return SeasonalCertificationOverride(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            feature_name=self.feature_name,
            visible=self.visible,
            row_count=self.row_count,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_certification_override(code: str, title: str) -> SeasonalCertificationOverride:
    """Starts a seasonal certification override in status idle."""
    return SeasonalCertificationOverride(
        code=code,
        title=title,
        watermark=0,
        feature_name="",
        visible=False,
        row_count=0,
        null_ratio=0.0,
        owner_team="",
        budget=0.0,
        bytes_scanned=0,
        channel="",
        status=SeasonalCertificationOverrideStatus.IDLE,
    )


class SeasonalCertificationOverrideStore(Protocol):
    """Keeps seasonal certification overrides by code."""

    def find(self, code: str) -> SeasonalCertificationOverride | None: ...

    def save(self, item: SeasonalCertificationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCertificationOverride]: ...


@dataclass
class MemorySeasonalCertificationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCertificationOverride]
    order: list[str]

    def find(self, code: str) -> SeasonalCertificationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCertificationOverride) -> None:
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

    def list(self) -> list[SeasonalCertificationOverride]:
        out: list[SeasonalCertificationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_certification_override_store() -> SeasonalCertificationOverrideStore:
    return MemorySeasonalCertificationOverrideStore(items={}, order=[])


@dataclass
class CachedSeasonalCertificationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCertificationOverrideStore
    entries: dict[str, SeasonalCertificationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCertificationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCertificationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCertificationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCertificationOverride]:
        return self.inner.list()


def new_cached_seasonal_certification_override_store(
    inner: MemorySeasonalCertificationOverrideStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCertificationOverrideStore:
    return CachedSeasonalCertificationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCertificationOverrideQuery:
    """Selects seasonal certification overrides. Empty fields match all."""

    owner_team: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCertificationOverride) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCertificationOverride]) -> list[SeasonalCertificationOverride]:
        matched: list[SeasonalCertificationOverride] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_certification_overrides(
    store: SeasonalCertificationOverrideStore,
    query: SeasonalCertificationOverrideQuery,
) -> list[SeasonalCertificationOverride]:
    return query.apply(store.list())


class SeasonalCertificationOverrideFactor(Protocol):
    """One step of the seasonal certification override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCertificationOverride, value: float) -> float: ...


@dataclass
class OwnerTeamSeasonalCertificationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: SeasonalCertificationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalCertificationOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalCertificationOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalCertificationOverrideWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: SeasonalCertificationOverride, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class FlaggedSeasonalCertificationOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCertificationOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalCertificationOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalCertificationOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalCertificationOverrideEngine:
    """Runs the seasonal certification override steps in order and keeps a trace of each."""

    steps: list[SeasonalCertificationOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalCertificationOverride) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalCertificationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_certification_override_engine(flags: Registry) -> SeasonalCertificationOverrideEngine:
    return SeasonalCertificationOverrideEngine(
        steps=[OwnerTeamSeasonalCertificationOverrideAdjuster(factors={"south": 1.38, "west": 1.26}), MinimumSeasonalCertificationOverrideAdjuster(minimum=37.8), SeasonalCertificationOverrideWatermarkOffsetAdjuster(weight=0.33), FlaggedSeasonalCertificationOverrideAdjuster(flags=flags, flag="seasonal-certification-override-adaptive", percent=-6.6), PercentSeasonalCertificationOverrideAdjuster(percent=0.9)],
        trace=[],
        floor=3.9,
        ceiling=35160.0,
    )


@dataclass
class SeasonalCertificationOverrideView:
    """How screens and exports show a seasonal certification override."""

    code: str
    title: str
    watermark: str
    feature_name: str
    visible_text: str
    row_count_text: str
    null_ratio: str
    owner_team: str
    budget_text: str
    bytes_scanned: str
    channel_text: str
    status_label: str


def to_seasonal_certification_override_view(
    item: SeasonalCertificationOverride,
) -> SeasonalCertificationOverrideView:
    return SeasonalCertificationOverrideView(
        code=truncate(item.code, 80),
        title=item.title,
        watermark=str(item.watermark),
        feature_name=item.feature_name,
        visible_text=f"{item.visible}",
        row_count_text=str(item.row_count),
        null_ratio=format(item.null_ratio, ".2f"),
        owner_team=truncate(item.owner_team, 120),
        budget_text=format(item.budget, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_certification_override_views(
    items: list[SeasonalCertificationOverride],
) -> list[SeasonalCertificationOverrideView]:
    views: list[SeasonalCertificationOverrideView] = []
    for item in items:
        views.append(to_seasonal_certification_override_view(item))
    return views


def sum_seasonal_certification_override_view(view: SeasonalCertificationOverrideView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_row_count = int(view.row_count_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_watermark) + float(parsed_row_count) + parsed_null_ratio


@dataclass
class SeasonalCertificationOverrideReport:
    """Totals of seasonal certification overrides by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_seasonal_certification_override_report(
    title: str,
    items: list[SeasonalCertificationOverride],
    clock: Clock,
) -> SeasonalCertificationOverrideReport:
    groups: dict[str, list[SeasonalCertificationOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalCertificationOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return SeasonalCertificationOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_certification_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_certification_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_certification_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
