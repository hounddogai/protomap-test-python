"""Adaptive analysis templates: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveAnalysisTemplateStatus(StrEnum):
    """Where a adaptive analysis template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveAnalysisTemplate:
    """A adaptive analysis template. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    attributes: dict[str, str]
    owner_id: str
    margin: float
    sample_rate: float
    channel: str
    archived: bool
    priority: int
    ends_at: int
    status: AdaptiveAnalysisTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAnalysisTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAnalysisTemplateStatus) -> bool:
        match self.status:
            case AdaptiveAnalysisTemplateStatus.OPEN:
                return next_ == AdaptiveAnalysisTemplateStatus.REOPENED
            case AdaptiveAnalysisTemplateStatus.IN_REVIEW:
                return next_ == AdaptiveAnalysisTemplateStatus.ARCHIVED
            case AdaptiveAnalysisTemplateStatus.RESOLVED:
                return next_ == AdaptiveAnalysisTemplateStatus.REOPENED or next_ == AdaptiveAnalysisTemplateStatus.ARCHIVED
            case AdaptiveAnalysisTemplateStatus.REOPENED:
                match next_:
                    case AdaptiveAnalysisTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAnalysisTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive analysis template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(self.sample_rate - self.margin, 2)

    def copy(self) -> AdaptiveAnalysisTemplate:
        return AdaptiveAnalysisTemplate(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            attributes=self.attributes,
            owner_id=self.owner_id,
            margin=self.margin,
            sample_rate=self.sample_rate,
            channel=self.channel,
            archived=self.archived,
            priority=self.priority,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_analysis_template(code: str, title: str) -> AdaptiveAnalysisTemplate:
    """Starts a adaptive analysis template in status open."""
    return AdaptiveAnalysisTemplate(
        code=code,
        title=title,
        threshold=0.0,
        attributes={},
        owner_id="",
        margin=0.0,
        sample_rate=0.0,
        channel="",
        archived=False,
        priority=0,
        ends_at=0,
        status=AdaptiveAnalysisTemplateStatus.OPEN,
    )


class AdaptiveAnalysisTemplateStore(Protocol):
    """Keeps adaptive analysis templates by code."""

    def find(self, code: str) -> AdaptiveAnalysisTemplate | None: ...

    def save(self, item: AdaptiveAnalysisTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAnalysisTemplate]: ...


@dataclass
class MemoryAdaptiveAnalysisTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAnalysisTemplate]
    order: list[str]

    def find(self, code: str) -> AdaptiveAnalysisTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAnalysisTemplate) -> None:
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

    def list(self) -> list[AdaptiveAnalysisTemplate]:
        out: list[AdaptiveAnalysisTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_analysis_template_store() -> AdaptiveAnalysisTemplateStore:
    return MemoryAdaptiveAnalysisTemplateStore(items={}, order=[])


@dataclass
class CachedAdaptiveAnalysisTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAnalysisTemplateStore
    entries: dict[str, AdaptiveAnalysisTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAnalysisTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAnalysisTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAnalysisTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAnalysisTemplate]:
        return self.inner.list()


def new_cached_adaptive_analysis_template_store(
    inner: MemoryAdaptiveAnalysisTemplateStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAnalysisTemplateStore:
    return CachedAdaptiveAnalysisTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAnalysisTemplateQuery:
    """Selects adaptive analysis templates. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAnalysisTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAnalysisTemplate]) -> list[AdaptiveAnalysisTemplate]:
        matched: list[AdaptiveAnalysisTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_analysis_templates(
    store: AdaptiveAnalysisTemplateStore,
    query: AdaptiveAnalysisTemplateQuery,
) -> list[AdaptiveAnalysisTemplate]:
    return query.apply(store.list())


class AdaptiveAnalysisTemplateStep(Protocol):
    """One step of the adaptive analysis template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float: ...


@dataclass
class RoundingAdaptiveAnalysisTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveAnalysisTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelAdaptiveAnalysisTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveAnalysisTemplateEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentAdaptiveAnalysisTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAdaptiveAnalysisTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveAnalysisTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveAnalysisTemplateEngine:
    """Runs the adaptive analysis template steps in order and keeps a trace of each."""

    steps: list[AdaptiveAnalysisTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveAnalysisTemplate) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[AdaptiveAnalysisTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_analysis_template_engine(flags: Registry) -> AdaptiveAnalysisTemplateEngine:
    return AdaptiveAnalysisTemplateEngine(
        steps=[RoundingAdaptiveAnalysisTemplateAdjuster(step=0.1), TieredAdaptiveAnalysisTemplateAdjuster(bounds=[1623.0, 2241.0, 2687.0, 9147.0], rates=[1.17, 1.03, 1.04, 1.03]), ChannelAdaptiveAnalysisTemplateAdjuster(factors={"north": 0.94, "west": 1.24, "central": 0.77}), AdaptiveAnalysisTemplateEndsAtOffsetAdjuster(weight=1.72), PercentAdaptiveAnalysisTemplateAdjuster(percent=-5.9), FlaggedAdaptiveAnalysisTemplateAdjuster(flags=flags, flag="adaptive-analysis-template-primary", percent=8.1)],
        trace=[],
        floor=1.8,
        ceiling=78182.1,
    )


@dataclass
class AdaptiveAnalysisTemplateView:
    """How screens and exports show a adaptive analysis template."""

    code: str
    title: str
    threshold: str
    owner_id_text: str
    margin: str
    sample_rate: str
    channel: str
    archived_text: str
    priority: str
    ends_at: str
    status_label: str


def to_adaptive_analysis_template_view(item: AdaptiveAnalysisTemplate) -> AdaptiveAnalysisTemplateView:
    return AdaptiveAnalysisTemplateView(
        code=truncate(item.code, 64),
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        owner_id_text=item.owner_id,
        margin=format(item.margin, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        channel=truncate(item.channel, 64),
        archived_text=f"{item.archived}",
        priority=str(item.priority),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_analysis_template_views(
    items: list[AdaptiveAnalysisTemplate],
) -> list[AdaptiveAnalysisTemplateView]:
    views: list[AdaptiveAnalysisTemplateView] = []
    for item in items:
        views.append(to_adaptive_analysis_template_view(item))
    return views


def sum_adaptive_analysis_template_view(view: AdaptiveAnalysisTemplateView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_margin = float(view.margin)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_threshold + parsed_margin + parsed_sample_rate


def adaptive_analysis_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_analysis_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_adaptive_analysis_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-analysis-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_analysis_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59194.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59194.0:
            break
        spent += amount
        accepted += 1
    return accepted
