"""Regional replay overrides: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.proposal.legacy_topic_tier import (
    LegacyTopicTier,
    normalize_legacy_topic_tier_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalReplayOverrideStatus(StrEnum):
    """Where a regional replay override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalReplayOverride:
    """The record of a regional replay override and its current status."""

    code: str
    name: str
    external_ref: str
    floor_value: float
    pinned: bool
    segment: str
    status: RegionalReplayOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayOverrideStatus) -> bool:
        match self.status:
            case RegionalReplayOverrideStatus.NEW:
                return next_ == RegionalReplayOverrideStatus.RUNNING or next_ == RegionalReplayOverrideStatus.DONE
            case RegionalReplayOverrideStatus.QUEUED:
                match next_:
                    case RegionalReplayOverrideStatus.DONE:
                        return True
                return False
            case RegionalReplayOverrideStatus.RUNNING:
                match next_:
                    case RegionalReplayOverrideStatus.DONE:
                        return True
                return False
            case RegionalReplayOverrideStatus.DONE:
                match next_:
                    case RegionalReplayOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalReplayOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> RegionalReplayOverride:
        return RegionalReplayOverride(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            pinned=self.pinned,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_replay_override(code: str, name: str) -> RegionalReplayOverride:
    """Starts a regional replay override in status new."""
    return RegionalReplayOverride(
        code=code,
        name=name,
        external_ref="",
        floor_value=0.0,
        pinned=False,
        segment="",
        status=RegionalReplayOverrideStatus.NEW,
    )


class RegionalReplayOverrideRule(Protocol):
    """A rule a regional replay override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplayOverride) -> list[str]: ...


@dataclass
class RegionalReplayOverrideRequiredSegmentRule:
    message: str

    def check(self, item: RegionalReplayOverride) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayOverridePinnedGuardRule:
    limit: float

    def check(self, item: RegionalReplayOverride) -> list[str]:
        if item.pinned and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RegionalReplayOverrideRequiredNameRule:
    message: str

    def check(self, item: RegionalReplayOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayOverrideExternalRefLengthRule:
    max_length: int

    def check(self, item: RegionalReplayOverride) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayOverrideSegmentLengthRule:
    max_length: int

    def check(self, item: RegionalReplayOverride) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayOverrideFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RegionalReplayOverride) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalReplayOverrideValidator:
    """Runs every rule of a regional replay override."""

    rules: list[RegionalReplayOverrideRule]

    def validate(self, item: RegionalReplayOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalReplayOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplayOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_override_validator() -> RegionalReplayOverrideValidator:
    return RegionalReplayOverrideValidator(
        rules=[RegionalReplayOverrideRequiredSegmentRule(message="regional replay override needs this field"), RegionalReplayOverridePinnedGuardRule(limit=3.8), RegionalReplayOverrideRequiredNameRule(message="regional replay override needs an entry"), RegionalReplayOverrideExternalRefLengthRule(max_length=16), RegionalReplayOverrideSegmentLengthRule(max_length=120), RegionalReplayOverrideFloorValueRangeRule(min=5.5, max=831.1)],
    )


class RegionalReplayOverrideStore(Protocol):
    """Keeps regional replay overrides by code."""

    def find(self, code: str) -> RegionalReplayOverride | None: ...

    def save(self, item: RegionalReplayOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalReplayOverride]: ...


@dataclass
class MemoryRegionalReplayOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalReplayOverride]
    order: list[str]

    def find(self, code: str) -> RegionalReplayOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalReplayOverride) -> None:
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

    def list(self) -> list[RegionalReplayOverride]:
        out: list[RegionalReplayOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_replay_override_store() -> RegionalReplayOverrideStore:
    return MemoryRegionalReplayOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalReplayOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalReplayOverrideStore
    entries: dict[str, RegionalReplayOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalReplayOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalReplayOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalReplayOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalReplayOverride]:
        return self.inner.list()


def new_cached_regional_replay_override_store(
    inner: MemoryRegionalReplayOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalReplayOverrideStore:
    return CachedRegionalReplayOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalReplayOverrideQuery:
    """Selects regional replay overrides. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalReplayOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalReplayOverride]) -> list[RegionalReplayOverride]:
        matched: list[RegionalReplayOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_replay_overrides(
    store: RegionalReplayOverrideStore,
    query: RegionalReplayOverrideQuery,
) -> list[RegionalReplayOverride]:
    return query.apply(store.list())


class RegionalReplayOverrideAdjuster(Protocol):
    """One step of the regional replay override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalReplayOverride, value: float) -> float: ...


@dataclass
class SegmentRegionalReplayOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalReplayOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalReplayOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalReplayOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalReplayOverrideFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: RegionalReplayOverride, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FlaggedRegionalReplayOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalReplayOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalReplayOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalReplayOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalReplayOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalReplayOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalReplayOverrideEngine:
    """Runs the regional replay override steps in order and keeps a trace of each."""

    steps: list[RegionalReplayOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalReplayOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalReplayOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_replay_override_engine(flags: Registry) -> RegionalReplayOverrideEngine:
    return RegionalReplayOverrideEngine(
        steps=[SegmentRegionalReplayOverrideAdjuster(factors={"east": 1.0}), TieredRegionalReplayOverrideAdjuster(bounds=[1233.0, 1683.0, 8499.0, 8584.0], rates=[0.95, 0.9, 1.01, 0.95]), RegionalReplayOverrideFloorValueOffsetAdjuster(weight=1.44), FlaggedRegionalReplayOverrideAdjuster(flags=flags, flag="regional-replay-override-scheduled", percent=1.9), RoundingRegionalReplayOverrideAdjuster(step=0.1), MinimumRegionalReplayOverrideAdjuster(minimum=27.6)],
        trace=[],
        floor=0.4,
        ceiling=3760.2,
    )


@dataclass
class RegionalReplayOverrideView:
    """How screens and exports show a regional replay override."""

    code: str
    name: str
    external_ref: str
    floor_value: str
    pinned_text: str
    segment: str
    status_label: str


def to_regional_replay_override_view(item: RegionalReplayOverride) -> RegionalReplayOverrideView:
    return RegionalReplayOverrideView(
        code=item.code,
        name=item.name,
        external_ref=truncate(item.external_ref, 40),
        floor_value=format(item.floor_value, ".2f"),
        pinned_text=f"{item.pinned}",
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_regional_replay_override_views(items: list[RegionalReplayOverride]) -> list[RegionalReplayOverrideView]:
    views: list[RegionalReplayOverrideView] = []
    for item in items:
        views.append(to_regional_replay_override_view(item))
    return views


def sum_regional_replay_override_view(view: RegionalReplayOverrideView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class RegionalReplayOverrideReport:
    """Totals of regional replay overrides by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_regional_replay_override_report(
    title: str,
    items: list[RegionalReplayOverride],
    clock: Clock,
) -> RegionalReplayOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalReplayOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_regional_replay_override(score: float) -> str:
    """Names the band a regional replay override score falls in."""
    if score < 17.7:
        return "low"
    if score < 28.2:
        return "medium"
    if score < 44.9:
        return "ok"
    if score < 89.0:
        return "watch"
    return "elevated"


def normalize_regional_replay_override_code(code: str) -> str:
    """Puts a regional replay override code in its canonical RRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RRO-"):
        return clean
    return f"RRO-{clean.replace(' ', '-')}"


def summarize_legacy_topic_tiers_for_override(items: list[LegacyTopicTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_regional_replay_overrides_from_tier(items: list[LegacyTopicTier]) -> list[RegionalReplayOverride]:
    out: list[RegionalReplayOverride] = []
    for item in items:
        derived = new_regional_replay_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_regional_replay_override(item: RegionalReplayOverride) -> str:
    return normalize_legacy_topic_tier_code(item.code)
