"""Adaptive retention adjustments: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.estimate.fallback_masking_rule_score import FallbackMaskingRuleScore
from acme_data.domains.governance.masking_rule.estimate.masking_rule_ledger import classify_masking_rule_ledger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveRetentionAdjustmentStatus(StrEnum):
    """Where a adaptive retention adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveRetentionAdjustment:
    """One adaptive retention adjustment, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    score: float
    version: int
    bytes_scanned: int
    dataset_id: str
    status: AdaptiveRetentionAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRetentionAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRetentionAdjustmentStatus) -> bool:
        match self.status:
            case AdaptiveRetentionAdjustmentStatus.DRAFT:
                match next_:
                    case AdaptiveRetentionAdjustmentStatus.ACTIVE:
                        return True
                return False
            case AdaptiveRetentionAdjustmentStatus.PENDING:
                return next_ == AdaptiveRetentionAdjustmentStatus.ACTIVE or next_ == AdaptiveRetentionAdjustmentStatus.SUSPENDED
            case AdaptiveRetentionAdjustmentStatus.ACTIVE:
                return next_ == AdaptiveRetentionAdjustmentStatus.SUSPENDED or next_ == AdaptiveRetentionAdjustmentStatus.CLOSED
            case AdaptiveRetentionAdjustmentStatus.SUSPENDED:
                match next_:
                    case AdaptiveRetentionAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRetentionAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive retention adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_volume(self) -> float:
        return round(float(self.version) + self.score, 2)

    def copy(self) -> AdaptiveRetentionAdjustment:
        return AdaptiveRetentionAdjustment(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            score=self.score,
            version=self.version,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_retention_adjustment(code: str, title: str) -> AdaptiveRetentionAdjustment:
    """Starts a adaptive retention adjustment in status draft."""
    return AdaptiveRetentionAdjustment(
        code=code,
        title=title,
        sample_rate=0.0,
        score=0.0,
        version=0,
        bytes_scanned=0,
        dataset_id="",
        status=AdaptiveRetentionAdjustmentStatus.DRAFT,
    )


class AdaptiveRetentionAdjustmentStore(Protocol):
    """Keeps adaptive retention adjustments by code."""

    def find(self, code: str) -> AdaptiveRetentionAdjustment | None: ...

    def save(self, item: AdaptiveRetentionAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRetentionAdjustment]: ...


@dataclass
class MemoryAdaptiveRetentionAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRetentionAdjustment]
    order: list[str]

    def find(self, code: str) -> AdaptiveRetentionAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRetentionAdjustment) -> None:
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

    def list(self) -> list[AdaptiveRetentionAdjustment]:
        out: list[AdaptiveRetentionAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_retention_adjustment_store() -> AdaptiveRetentionAdjustmentStore:
    return MemoryAdaptiveRetentionAdjustmentStore(items={}, order=[])


@dataclass
class CachedAdaptiveRetentionAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRetentionAdjustmentStore
    entries: dict[str, AdaptiveRetentionAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRetentionAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRetentionAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRetentionAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRetentionAdjustment]:
        return self.inner.list()


def new_cached_adaptive_retention_adjustment_store(
    inner: MemoryAdaptiveRetentionAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRetentionAdjustmentStore:
    return CachedAdaptiveRetentionAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRetentionAdjustmentQuery:
    """Selects adaptive retention adjustments. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRetentionAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRetentionAdjustment]) -> list[AdaptiveRetentionAdjustment]:
        matched: list[AdaptiveRetentionAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_retention_adjustments(
    store: AdaptiveRetentionAdjustmentStore,
    query: AdaptiveRetentionAdjustmentQuery,
) -> list[AdaptiveRetentionAdjustment]:
    return query.apply(store.list())


class AdaptiveRetentionAdjustmentFactor(Protocol):
    """One step of the adaptive retention adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRetentionAdjustment, value: float) -> float: ...


@dataclass
class PercentAdaptiveRetentionAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveRetentionAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveRetentionAdjustmentScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: AdaptiveRetentionAdjustment, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingAdaptiveRetentionAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveRetentionAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveRetentionAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveRetentionAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveRetentionAdjustmentEngine:
    """Runs the adaptive retention adjustment steps in order and keeps a trace of each."""

    steps: list[AdaptiveRetentionAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveRetentionAdjustment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveRetentionAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_retention_adjustment_engine() -> AdaptiveRetentionAdjustmentEngine:
    return AdaptiveRetentionAdjustmentEngine(
        steps=[PercentAdaptiveRetentionAdjustmentAdjuster(percent=-21.4), AdaptiveRetentionAdjustmentScoreOffsetAdjuster(weight=0.19), RoundingAdaptiveRetentionAdjustmentAdjuster(step=0.25), TieredAdaptiveRetentionAdjustmentAdjuster(bounds=[5234.0, 8926.0], rates=[1.16, 1.08])],
        trace=[],
        floor=4.3,
        ceiling=37975.9,
    )


@dataclass
class AdaptiveRetentionAdjustmentView:
    """How screens and exports show a adaptive retention adjustment."""

    code: str
    title: str
    sample_rate: str
    score: str
    version_text: str
    bytes_scanned: str
    dataset_id_text: str
    status_label: str


def to_adaptive_retention_adjustment_view(item: AdaptiveRetentionAdjustment) -> AdaptiveRetentionAdjustmentView:
    return AdaptiveRetentionAdjustmentView(
        code=item.code,
        title=truncate(item.title, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        score=format(item.score, ".2f"),
        version_text=str(item.version),
        bytes_scanned=str(item.bytes_scanned),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_retention_adjustment_views(
    items: list[AdaptiveRetentionAdjustment],
) -> list[AdaptiveRetentionAdjustmentView]:
    views: list[AdaptiveRetentionAdjustmentView] = []
    for item in items:
        views.append(to_adaptive_retention_adjustment_view(item))
    return views


def sum_adaptive_retention_adjustment_view(view: AdaptiveRetentionAdjustmentView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_score = float(view.score)
    parsed_version = int(view.version_text)
    return parsed_sample_rate + parsed_score + float(parsed_version)


@dataclass
class AdaptiveRetentionAdjustmentReport:
    """Totals of adaptive retention adjustments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_retention_adjustment_report(
    title: str,
    items: list[AdaptiveRetentionAdjustment],
    clock: Clock,
) -> AdaptiveRetentionAdjustmentReport:
    groups: dict[str, list[AdaptiveRetentionAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveRetentionAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveRetentionAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_retention_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_retention_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_adaptive_retention_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-retention-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_masking_rule_scores_for_adjustment(
    items: list[FallbackMaskingRuleScore],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_retention_adjustments_from_score(
    items: list[FallbackMaskingRuleScore],
) -> list[AdaptiveRetentionAdjustment]:
    out: list[AdaptiveRetentionAdjustment] = []
    for item in items:
        derived = new_adaptive_retention_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_adaptive_retention_adjustment(item: AdaptiveRetentionAdjustment) -> str:
    return classify_masking_rule_ledger(item.adjusted_volume())
