"""Adaptive idle cluster summaries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.threshold.global_query_cost_threshold import (
    GlobalQueryCostThreshold,
    global_query_cost_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveIdleClusterSummaryStatus(StrEnum):
    """Where a adaptive idle cluster summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveIdleClusterSummary:
    """The record of a adaptive idle cluster summary and its current status."""

    code: str
    name: str
    null_ratio: float
    score: float
    floor_value: float
    retries: int
    pinned: bool
    owner_id: str
    channel: str
    watermark: int
    owner_team: str
    status: AdaptiveIdleClusterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIdleClusterSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIdleClusterSummaryStatus) -> bool:
        match self.status:
            case AdaptiveIdleClusterSummaryStatus.REQUESTED:
                match next_:
                    case AdaptiveIdleClusterSummaryStatus.GRANTED | AdaptiveIdleClusterSummaryStatus.REVOKED:
                        return True
                return False
            case AdaptiveIdleClusterSummaryStatus.GRANTED:
                return next_ == AdaptiveIdleClusterSummaryStatus.REVOKED or next_ == AdaptiveIdleClusterSummaryStatus.EXPIRED
            case AdaptiveIdleClusterSummaryStatus.REVOKED:
                return next_ == AdaptiveIdleClusterSummaryStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveIdleClusterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive idle cluster summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive idle cluster summary'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.retries) * self.null_ratio, 2)

    def copy(self) -> AdaptiveIdleClusterSummary:
        return AdaptiveIdleClusterSummary(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            score=self.score,
            floor_value=self.floor_value,
            retries=self.retries,
            pinned=self.pinned,
            owner_id=self.owner_id,
            channel=self.channel,
            watermark=self.watermark,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_idle_cluster_summary(code: str, name: str) -> AdaptiveIdleClusterSummary:
    """Starts a adaptive idle cluster summary in status requested."""
    return AdaptiveIdleClusterSummary(
        code=code,
        name=name,
        null_ratio=0.0,
        score=0.0,
        floor_value=0.0,
        retries=0,
        pinned=False,
        owner_id="",
        channel="",
        watermark=0,
        owner_team="",
        status=AdaptiveIdleClusterSummaryStatus.REQUESTED,
    )


class AdaptiveIdleClusterSummaryRule(Protocol):
    """A rule a adaptive idle cluster summary must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIdleClusterSummary) -> list[str]: ...


@dataclass
class AdaptiveIdleClusterSummaryCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveIdleClusterSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveIdleClusterSummaryChannelLengthRule:
    max_length: int

    def check(self, item: AdaptiveIdleClusterSummary) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIdleClusterSummaryFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveIdleClusterSummary) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveIdleClusterSummaryValidator:
    """Runs every rule of a adaptive idle cluster summary."""

    rules: list[AdaptiveIdleClusterSummaryRule]

    def validate(self, item: AdaptiveIdleClusterSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveIdleClusterSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIdleClusterSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_idle_cluster_summary_validator() -> AdaptiveIdleClusterSummaryValidator:
    return AdaptiveIdleClusterSummaryValidator(
        rules=[AdaptiveIdleClusterSummaryCodePrefixRule(prefix="ACM"), AdaptiveIdleClusterSummaryChannelLengthRule(max_length=32), AdaptiveIdleClusterSummaryFloorValueRangeRule(min=0.8, max=576.2)],
    )


class AdaptiveIdleClusterSummaryStore(Protocol):
    """Keeps adaptive idle cluster summaries by code."""

    def find(self, code: str) -> AdaptiveIdleClusterSummary | None: ...

    def save(self, item: AdaptiveIdleClusterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIdleClusterSummary]: ...


@dataclass
class MemoryAdaptiveIdleClusterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIdleClusterSummary]
    order: list[str]

    def find(self, code: str) -> AdaptiveIdleClusterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIdleClusterSummary) -> None:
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

    def list(self) -> list[AdaptiveIdleClusterSummary]:
        out: list[AdaptiveIdleClusterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_idle_cluster_summary_store() -> AdaptiveIdleClusterSummaryStore:
    return MemoryAdaptiveIdleClusterSummaryStore(items={}, order=[])


@dataclass
class CachedAdaptiveIdleClusterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIdleClusterSummaryStore
    entries: dict[str, AdaptiveIdleClusterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIdleClusterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIdleClusterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIdleClusterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIdleClusterSummary]:
        return self.inner.list()


def new_cached_adaptive_idle_cluster_summary_store(
    inner: MemoryAdaptiveIdleClusterSummaryStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIdleClusterSummaryStore:
    return CachedAdaptiveIdleClusterSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIdleClusterSummaryQuery:
    """Selects adaptive idle cluster summaries. Empty fields match all."""

    channel: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIdleClusterSummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIdleClusterSummary]) -> list[AdaptiveIdleClusterSummary]:
        matched: list[AdaptiveIdleClusterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_idle_cluster_summaries(
    store: AdaptiveIdleClusterSummaryStore,
    query: AdaptiveIdleClusterSummaryQuery,
) -> list[AdaptiveIdleClusterSummary]:
    return query.apply(store.list())


class AdaptiveIdleClusterSummaryModifier(Protocol):
    """One step of the adaptive idle cluster summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveIdleClusterSummary, value: float) -> float: ...


@dataclass
class PercentAdaptiveIdleClusterSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveIdleClusterSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveIdleClusterSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveIdleClusterSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveIdleClusterSummaryWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: AdaptiveIdleClusterSummary, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class FlaggedAdaptiveIdleClusterSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveIdleClusterSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveIdleClusterSummaryEngine:
    """Runs the adaptive idle cluster summary steps in order and keeps a trace of each."""

    steps: list[AdaptiveIdleClusterSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveIdleClusterSummary) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveIdleClusterSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_idle_cluster_summary_engine(flags: Registry) -> AdaptiveIdleClusterSummaryEngine:
    return AdaptiveIdleClusterSummaryEngine(
        steps=[PercentAdaptiveIdleClusterSummaryAdjuster(percent=-17.8), MinimumAdaptiveIdleClusterSummaryAdjuster(minimum=18.7), AdaptiveIdleClusterSummaryWatermarkOffsetAdjuster(weight=0.49), FlaggedAdaptiveIdleClusterSummaryAdjuster(flags=flags, flag="adaptive-idle-cluster-summary-scheduled", percent=3.0)],
        trace=[],
        floor=1.9,
        ceiling=75346.1,
    )


@dataclass
class AdaptiveIdleClusterSummaryView:
    """How screens and exports show a adaptive idle cluster summary."""

    code_text: str
    name: str
    null_ratio: str
    score: str
    floor_value: str
    retries: str
    pinned_text: str
    owner_id: str
    channel_text: str
    watermark_text: str
    owner_team: str
    status_label: str


def to_adaptive_idle_cluster_summary_view(item: AdaptiveIdleClusterSummary) -> AdaptiveIdleClusterSummaryView:
    return AdaptiveIdleClusterSummaryView(
        code_text=item.code,
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        score=format(item.score, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        retries=str(item.retries),
        pinned_text=f"{item.pinned}",
        owner_id=item.owner_id,
        channel_text=item.channel,
        watermark_text=str(item.watermark),
        owner_team=truncate(item.owner_team, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_idle_cluster_summary_views(
    items: list[AdaptiveIdleClusterSummary],
) -> list[AdaptiveIdleClusterSummaryView]:
    views: list[AdaptiveIdleClusterSummaryView] = []
    for item in items:
        views.append(to_adaptive_idle_cluster_summary_view(item))
    return views


def sum_adaptive_idle_cluster_summary_view(view: AdaptiveIdleClusterSummaryView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_score = float(view.score)
    parsed_floor_value = float(view.floor_value)
    return parsed_null_ratio + parsed_score + parsed_floor_value


@dataclass
class AdaptiveIdleClusterSummaryReport:
    """Totals of adaptive idle cluster summaries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_adaptive_idle_cluster_summary_report(
    title: str,
    items: list[AdaptiveIdleClusterSummary],
    clock: Clock,
) -> AdaptiveIdleClusterSummaryReport:
    groups: dict[str, list[AdaptiveIdleClusterSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveIdleClusterSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveIdleClusterSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveIdleClusterSummaryDesk:
    """Moves adaptive idle cluster summaries through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIdleClusterSummaryStore
    validator: AdaptiveIdleClusterSummaryValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveIdleClusterSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIdleClusterSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIdleClusterSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster summary {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_idle_cluster_summary_desk(
    store: AdaptiveIdleClusterSummaryStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveIdleClusterSummaryDesk:
    return AdaptiveIdleClusterSummaryDesk(
        store=store,
        validator=default_adaptive_idle_cluster_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_idle_cluster_summary_engine(flags),
    )


def classify_adaptive_idle_cluster_summary(score: float) -> str:
    """Names the band a adaptive idle cluster summary score falls in."""
    if score < 45.2:
        return "ok"
    if score < 62.7:
        return "elevated"
    if score < 84.3:
        return "high"
    if score < 92.2:
        return "watch"
    return "minimal"


def merge_adaptive_idle_cluster_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_query_cost_thresholds_for_summary(items: list[GlobalQueryCostThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_adaptive_idle_cluster_summaries_from_threshold(
    items: list[GlobalQueryCostThreshold],
) -> list[AdaptiveIdleClusterSummary]:
    out: list[AdaptiveIdleClusterSummary] = []
    for item in items:
        derived = new_adaptive_idle_cluster_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_adaptive_idle_cluster_summary(item: AdaptiveIdleClusterSummary) -> float:
    return global_query_cost_threshold_weight(9, True)
