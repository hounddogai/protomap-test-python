"""Scheduled masking rule thresholds: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledMaskingRuleThresholdStatus(StrEnum):
    """Where a scheduled masking rule threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledMaskingRuleThreshold:
    """A scheduled masking rule threshold. Its code is unique within a tenant."""

    code: str
    label: str
    reviewer: str
    accuracy: float
    freshness_hours: int
    timezone: str
    active: bool
    limit: int
    model_id: str
    status: ScheduledMaskingRuleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMaskingRuleThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMaskingRuleThresholdStatus) -> bool:
        match self.status:
            case ScheduledMaskingRuleThresholdStatus.PLANNED:
                return next_ == ScheduledMaskingRuleThresholdStatus.SCHEDULED
            case ScheduledMaskingRuleThresholdStatus.SCHEDULED:
                return next_ == ScheduledMaskingRuleThresholdStatus.COMPLETED or next_ == ScheduledMaskingRuleThresholdStatus.CANCELLED
            case ScheduledMaskingRuleThresholdStatus.IN_PROGRESS:
                return next_ == ScheduledMaskingRuleThresholdStatus.COMPLETED
            case ScheduledMaskingRuleThresholdStatus.COMPLETED:
                match next_:
                    case ScheduledMaskingRuleThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMaskingRuleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled masking rule threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled masking rule threshold'} {self.code}"

    def projected_total(self) -> float:
        return round(self.accuracy + float(self.limit), 2)

    def copy(self) -> ScheduledMaskingRuleThreshold:
        return ScheduledMaskingRuleThreshold(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            active=self.active,
            limit=self.limit,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_masking_rule_threshold(code: str, label: str) -> ScheduledMaskingRuleThreshold:
    """Starts a scheduled masking rule threshold in status planned."""
    return ScheduledMaskingRuleThreshold(
        code=code,
        label=label,
        reviewer="",
        accuracy=0.0,
        freshness_hours=0,
        timezone="",
        active=False,
        limit=0,
        model_id="",
        status=ScheduledMaskingRuleThresholdStatus.PLANNED,
    )


class ScheduledMaskingRuleThresholdStore(Protocol):
    """Keeps scheduled masking rule thresholds by code."""

    def find(self, code: str) -> ScheduledMaskingRuleThreshold | None: ...

    def save(self, item: ScheduledMaskingRuleThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMaskingRuleThreshold]: ...


@dataclass
class MemoryScheduledMaskingRuleThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMaskingRuleThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledMaskingRuleThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMaskingRuleThreshold) -> None:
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

    def list(self) -> list[ScheduledMaskingRuleThreshold]:
        out: list[ScheduledMaskingRuleThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_masking_rule_threshold_store() -> ScheduledMaskingRuleThresholdStore:
    return MemoryScheduledMaskingRuleThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledMaskingRuleThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMaskingRuleThresholdStore
    entries: dict[str, ScheduledMaskingRuleThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMaskingRuleThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMaskingRuleThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMaskingRuleThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMaskingRuleThreshold]:
        return self.inner.list()


def new_cached_scheduled_masking_rule_threshold_store(
    inner: MemoryScheduledMaskingRuleThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMaskingRuleThresholdStore:
    return CachedScheduledMaskingRuleThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMaskingRuleThresholdQuery:
    """Selects scheduled masking rule thresholds. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMaskingRuleThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMaskingRuleThreshold]) -> list[ScheduledMaskingRuleThreshold]:
        matched: list[ScheduledMaskingRuleThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_masking_rule_thresholds(
    store: ScheduledMaskingRuleThresholdStore,
    query: ScheduledMaskingRuleThresholdQuery,
) -> list[ScheduledMaskingRuleThreshold]:
    return query.apply(store.list())


class ScheduledMaskingRuleThresholdAdjuster(Protocol):
    """One step of the scheduled masking rule threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMaskingRuleThreshold, value: float) -> float: ...


@dataclass
class FlaggedScheduledMaskingRuleThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMaskingRuleThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledMaskingRuleThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMaskingRuleThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledMaskingRuleThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMaskingRuleThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMaskingRuleThresholdEngine:
    """Runs the scheduled masking rule threshold steps in order and keeps a trace of each."""

    steps: list[ScheduledMaskingRuleThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledMaskingRuleThreshold) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMaskingRuleThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_masking_rule_threshold_engine(flags: Registry) -> ScheduledMaskingRuleThresholdEngine:
    return ScheduledMaskingRuleThresholdEngine(
        steps=[FlaggedScheduledMaskingRuleThresholdAdjuster(flags=flags, flag="scheduled-masking-rule-threshold-adaptive", percent=0.8), TieredScheduledMaskingRuleThresholdAdjuster(bounds=[7025.0, 8473.0, 9747.0, 9973.0], rates=[1.05, 0.93, 1.17, 1.12]), RoundingScheduledMaskingRuleThresholdAdjuster(step=0.1)],
        trace=[],
        floor=1.8,
        ceiling=28808.5,
    )


@dataclass
class ScheduledMaskingRuleThresholdView:
    """How screens and exports show a scheduled masking rule threshold."""

    code: str
    label_text: str
    reviewer: str
    accuracy: str
    freshness_hours: str
    timezone_text: str
    active_text: str
    limit: str
    model_id: str
    status_label: str


def to_scheduled_masking_rule_threshold_view(
    item: ScheduledMaskingRuleThreshold,
) -> ScheduledMaskingRuleThresholdView:
    return ScheduledMaskingRuleThresholdView(
        code=item.code,
        label_text=item.label,
        reviewer=item.reviewer,
        accuracy=format(item.accuracy, ".2f"),
        freshness_hours=str(item.freshness_hours),
        timezone_text=item.timezone,
        active_text=f"{item.active}",
        limit=str(item.limit),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_masking_rule_threshold_views(
    items: list[ScheduledMaskingRuleThreshold],
) -> list[ScheduledMaskingRuleThresholdView]:
    views: list[ScheduledMaskingRuleThresholdView] = []
    for item in items:
        views.append(to_scheduled_masking_rule_threshold_view(item))
    return views


def sum_scheduled_masking_rule_threshold_view(view: ScheduledMaskingRuleThresholdView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_limit = int(view.limit)
    return parsed_accuracy + float(parsed_freshness_hours) + float(parsed_limit)


@dataclass
class ScheduledMaskingRuleThresholdReport:
    """Totals of scheduled masking rule thresholds by label."""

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


def build_scheduled_masking_rule_threshold_report(
    title: str,
    items: list[ScheduledMaskingRuleThreshold],
    clock: Clock,
) -> ScheduledMaskingRuleThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledMaskingRuleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_masking_rule_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_scheduled_masking_rule_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-masking-rule-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_masking_rule_threshold(score: float) -> str:
    """Names the band a scheduled masking rule threshold score falls in."""
    if score < 15.4:
        return "elevated"
    if score < 94.4:
        return "minimal"
    return "critical"


def normalize_scheduled_masking_rule_threshold_code(code: str) -> str:
    """Puts a scheduled masking rule threshold code in its canonical SMRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMRT-"):
        return clean
    return f"SMRT-{clean.replace(' ', '-')}"
