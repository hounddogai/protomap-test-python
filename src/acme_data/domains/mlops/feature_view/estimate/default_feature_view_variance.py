"""Default feature view variances: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class DefaultFeatureViewVarianceStatus(StrEnum):
    """Where a default feature view variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultFeatureViewVariance:
    """One default feature view variance, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    rate: float
    external_ref: str
    status: DefaultFeatureViewVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewVarianceStatus) -> bool:
        match self.status:
            case DefaultFeatureViewVarianceStatus.CREATED:
                match next_:
                    case DefaultFeatureViewVarianceStatus.VALIDATED | DefaultFeatureViewVarianceStatus.PUBLISHED:
                        return True
                return False
            case DefaultFeatureViewVarianceStatus.VALIDATED:
                match next_:
                    case DefaultFeatureViewVarianceStatus.PUBLISHED | DefaultFeatureViewVarianceStatus.RETIRED:
                        return True
                return False
            case DefaultFeatureViewVarianceStatus.PUBLISHED:
                return next_ == DefaultFeatureViewVarianceStatus.RETIRED
        return False

    def move_to(self, next_: DefaultFeatureViewVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) + self.rate, 2)

    def copy(self) -> DefaultFeatureViewVariance:
        return DefaultFeatureViewVariance(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            rate=self.rate,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_feature_view_variance(code: str, title: str) -> DefaultFeatureViewVariance:
    """Starts a default feature view variance in status created."""
    return DefaultFeatureViewVariance(
        code=code,
        title=title,
        grace_days=0,
        rate=0.0,
        external_ref="",
        status=DefaultFeatureViewVarianceStatus.CREATED,
    )


class DefaultFeatureViewVarianceStore(Protocol):
    """Keeps default feature view variances by code."""

    def find(self, code: str) -> DefaultFeatureViewVariance | None: ...

    def save(self, item: DefaultFeatureViewVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewVariance]: ...


@dataclass
class MemoryDefaultFeatureViewVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewVariance]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewVariance) -> None:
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

    def list(self) -> list[DefaultFeatureViewVariance]:
        out: list[DefaultFeatureViewVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_variance_store() -> DefaultFeatureViewVarianceStore:
    return MemoryDefaultFeatureViewVarianceStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewVarianceStore
    entries: dict[str, DefaultFeatureViewVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewVariance]:
        return self.inner.list()


def new_cached_default_feature_view_variance_store(
    inner: MemoryDefaultFeatureViewVarianceStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewVarianceStore:
    return CachedDefaultFeatureViewVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewVarianceQuery:
    """Selects default feature view variances. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewVariance]) -> list[DefaultFeatureViewVariance]:
        matched: list[DefaultFeatureViewVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_variances(
    store: DefaultFeatureViewVarianceStore,
    query: DefaultFeatureViewVarianceQuery,
) -> list[DefaultFeatureViewVariance]:
    return query.apply(store.list())


class DefaultFeatureViewVarianceModifier(Protocol):
    """One step of the default feature view variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultFeatureViewVariance, value: float) -> float: ...


@dataclass
class TitleDefaultFeatureViewVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultFeatureViewVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultFeatureViewVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultFeatureViewVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultFeatureViewVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultFeatureViewVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultFeatureViewVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultFeatureViewVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultFeatureViewVarianceEngine:
    """Runs the default feature view variance steps in order and keeps a trace of each."""

    steps: list[DefaultFeatureViewVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultFeatureViewVariance) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[DefaultFeatureViewVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_feature_view_variance_engine(flags: Registry) -> DefaultFeatureViewVarianceEngine:
    return DefaultFeatureViewVarianceEngine(
        steps=[TitleDefaultFeatureViewVarianceAdjuster(factors={"south": 0.87, "central": 1.18, "retail": 1.04}), CapDefaultFeatureViewVarianceAdjuster(cap=46979.0), FlaggedDefaultFeatureViewVarianceAdjuster(flags=flags, flag="default-feature-view-variance-global", percent=7.1), PercentDefaultFeatureViewVarianceAdjuster(percent=16.8)],
        trace=[],
        floor=1.9,
        ceiling=79577.7,
    )


@dataclass
class DefaultFeatureViewVarianceView:
    """How screens and exports show a default feature view variance."""

    code: str
    title_text: str
    grace_days: str
    rate_text: str
    external_ref: str
    status_label: str


def to_default_feature_view_variance_view(item: DefaultFeatureViewVariance) -> DefaultFeatureViewVarianceView:
    return DefaultFeatureViewVarianceView(
        code=item.code,
        title_text=item.title,
        grace_days=str(item.grace_days),
        rate_text=format(item.rate, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_feature_view_variance_views(
    items: list[DefaultFeatureViewVariance],
) -> list[DefaultFeatureViewVarianceView]:
    views: list[DefaultFeatureViewVarianceView] = []
    for item in items:
        views.append(to_default_feature_view_variance_view(item))
    return views


def sum_default_feature_view_variance_view(view: DefaultFeatureViewVarianceView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_rate = float(view.rate_text)
    return float(parsed_grace_days) + parsed_rate


def default_feature_view_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_default_feature_view_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
