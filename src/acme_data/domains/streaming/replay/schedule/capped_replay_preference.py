"""Capped replay preferences: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.plan.dead_letter_metric import normalize_dead_letter_metric_code
from acme_data.domains.streaming.dead_letter.plan.scheduled_dead_letter_plan import ScheduledDeadLetterPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedReplayPreferenceStatus(StrEnum):
    """Where a capped replay preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedReplayPreference:
    """One capped replay preference, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    reviewer: str
    visible: bool
    freshness_hours: int
    notes: str
    duration_minutes: int
    updated_at: int
    region: str
    status: CappedReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedReplayPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedReplayPreferenceStatus) -> bool:
        match self.status:
            case CappedReplayPreferenceStatus.IDLE:
                return next_ == CappedReplayPreferenceStatus.DRAINING or next_ == CappedReplayPreferenceStatus.STOPPED
            case CappedReplayPreferenceStatus.WARMING:
                return next_ == CappedReplayPreferenceStatus.DRAINING or next_ == CappedReplayPreferenceStatus.STOPPED
            case CappedReplayPreferenceStatus.READY:
                return next_ == CappedReplayPreferenceStatus.DRAINING
            case CappedReplayPreferenceStatus.DRAINING:
                match next_:
                    case CappedReplayPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'capped replay preference'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) * float(self.freshness_hours), 2)

    def copy(self) -> CappedReplayPreference:
        return CappedReplayPreference(
            code=self.code,
            title=self.title,
            country=self.country,
            reviewer=self.reviewer,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_replay_preference(code: str, title: str) -> CappedReplayPreference:
    """Starts a capped replay preference in status idle."""
    return CappedReplayPreference(
        code=code,
        title=title,
        country="",
        reviewer="",
        visible=False,
        freshness_hours=0,
        notes="",
        duration_minutes=0,
        updated_at=0,
        region="",
        status=CappedReplayPreferenceStatus.IDLE,
    )


class CappedReplayPreferenceRule(Protocol):
    """A rule a capped replay preference must pass. Check returns its problems, or none."""

    def check(self, item: CappedReplayPreference) -> list[str]: ...


@dataclass
class CappedReplayPreferenceAllowedRegionRule:
    allowed: list[str]

    def check(self, item: CappedReplayPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is blocked"]
        return []


@dataclass
class CappedReplayPreferenceCountryLengthRule:
    max_length: int

    def check(self, item: CappedReplayPreference) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedReplayPreferenceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CappedReplayPreference) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class CappedReplayPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: CappedReplayPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedReplayPreferenceReviewerLengthRule:
    max_length: int

    def check(self, item: CappedReplayPreference) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedReplayPreferenceRequiredReviewerRule:
    message: str

    def check(self, item: CappedReplayPreference) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedReplayPreferenceValidator:
    """Runs every rule of a capped replay preference."""

    rules: list[CappedReplayPreferenceRule]

    def validate(self, item: CappedReplayPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedReplayPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedReplayPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_replay_preference_validator() -> CappedReplayPreferenceValidator:
    return CappedReplayPreferenceValidator(
        rules=[CappedReplayPreferenceAllowedRegionRule(allowed=["primary", "manual"]), CappedReplayPreferenceCountryLengthRule(max_length=120), CappedReplayPreferenceFreshnessHoursRangeRule(min=80, max=3600), CappedReplayPreferenceCodePrefixRule(prefix="X"), CappedReplayPreferenceReviewerLengthRule(max_length=80), CappedReplayPreferenceRequiredReviewerRule(message="capped replay preference needs an entry")],
    )


class CappedReplayPreferenceStore(Protocol):
    """Keeps capped replay preferences by code."""

    def find(self, code: str) -> CappedReplayPreference | None: ...

    def save(self, item: CappedReplayPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedReplayPreference]: ...


@dataclass
class MemoryCappedReplayPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedReplayPreference]
    order: list[str]

    def find(self, code: str) -> CappedReplayPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedReplayPreference) -> None:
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

    def list(self) -> list[CappedReplayPreference]:
        out: list[CappedReplayPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_replay_preference_store() -> CappedReplayPreferenceStore:
    return MemoryCappedReplayPreferenceStore(items={}, order=[])


@dataclass
class CachedCappedReplayPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedReplayPreferenceStore
    entries: dict[str, CappedReplayPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedReplayPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedReplayPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedReplayPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedReplayPreference]:
        return self.inner.list()


def new_cached_capped_replay_preference_store(
    inner: MemoryCappedReplayPreferenceStore,
    ttl: int,
    clock: Clock,
) -> CappedReplayPreferenceStore:
    return CachedCappedReplayPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedReplayPreferenceQuery:
    """Selects capped replay preferences. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedReplayPreference) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedReplayPreference]) -> list[CappedReplayPreference]:
        matched: list[CappedReplayPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_replay_preferences(
    store: CappedReplayPreferenceStore,
    query: CappedReplayPreferenceQuery,
) -> list[CappedReplayPreference]:
    return query.apply(store.list())


class CappedReplayPreferenceAdjuster(Protocol):
    """One step of the capped replay preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedReplayPreference, value: float) -> float: ...


@dataclass
class PercentCappedReplayPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedReplayPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedReplayPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedReplayPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedReplayPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedReplayPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedReplayPreferenceFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: CappedReplayPreference, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class FlaggedCappedReplayPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedReplayPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedReplayPreferenceEngine:
    """Runs the capped replay preference steps in order and keeps a trace of each."""

    steps: list[CappedReplayPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedReplayPreference) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedReplayPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_replay_preference_engine(flags: Registry) -> CappedReplayPreferenceEngine:
    return CappedReplayPreferenceEngine(
        steps=[PercentCappedReplayPreferenceAdjuster(percent=4.9), MinimumCappedReplayPreferenceAdjuster(minimum=8.5), CapCappedReplayPreferenceAdjuster(cap=39394.0), CappedReplayPreferenceFreshnessHoursOffsetAdjuster(weight=0.14), FlaggedCappedReplayPreferenceAdjuster(flags=flags, flag="capped-replay-preference-tiered", percent=9.2)],
        trace=[],
        floor=0.1,
        ceiling=7915.9,
    )


@dataclass
class CappedReplayPreferenceView:
    """How screens and exports show a capped replay preference."""

    code_text: str
    title: str
    country: str
    reviewer: str
    visible_text: str
    freshness_hours: str
    notes: str
    duration_minutes: str
    updated_at_text: str
    region: str
    status_label: str


def to_capped_replay_preference_view(item: CappedReplayPreference) -> CappedReplayPreferenceView:
    return CappedReplayPreferenceView(
        code_text=item.code,
        title=item.title,
        country=item.country,
        reviewer=item.reviewer,
        visible_text=f"{item.visible}",
        freshness_hours=str(item.freshness_hours),
        notes=item.notes,
        duration_minutes=str(item.duration_minutes),
        updated_at_text=str(item.updated_at),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_capped_replay_preference_views(items: list[CappedReplayPreference]) -> list[CappedReplayPreferenceView]:
    views: list[CappedReplayPreferenceView] = []
    for item in items:
        views.append(to_capped_replay_preference_view(item))
    return views


def sum_capped_replay_preference_view(view: CappedReplayPreferenceView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_freshness_hours) + float(parsed_duration_minutes) + float(parsed_updated_at)


@dataclass
class CappedReplayPreferenceReport:
    """Totals of capped replay preferences by country."""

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


def build_capped_replay_preference_report(
    title: str,
    items: list[CappedReplayPreference],
    clock: Clock,
) -> CappedReplayPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedReplayPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_replay_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_capped_replay_preference(score: float) -> str:
    """Names the band a capped replay preference score falls in."""
    if score < 30.8:
        return "minimal"
    if score < 49.2:
        return "medium"
    if score < 67.5:
        return "critical"
    if score < 97.4:
        return "elevated"
    return "high"


def summarize_scheduled_dead_letter_plans_for_preference(items: list[ScheduledDeadLetterPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_capped_replay_preferences_from_plan(
    items: list[ScheduledDeadLetterPlan],
) -> list[CappedReplayPreference]:
    out: list[CappedReplayPreference] = []
    for item in items:
        derived = new_capped_replay_preference(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_capped_replay_preference(item: CappedReplayPreference) -> str:
    return normalize_dead_letter_metric_code(item.code)
