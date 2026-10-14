"""Feature view bundles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FeatureViewBundleStatus(StrEnum):
    """Where a feature view bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FeatureViewBundle:
    """The record of a feature view bundle and its current status."""

    code: str
    name: str
    locale: str
    checksum: str
    window_days: int
    sample_rate: float
    status: FeatureViewBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FeatureViewBundleStatus) -> bool:
        match self.status:
            case FeatureViewBundleStatus.PROPOSED:
                return next_ == FeatureViewBundleStatus.APPROVED or next_ == FeatureViewBundleStatus.REJECTED
            case FeatureViewBundleStatus.APPROVED:
                return next_ == FeatureViewBundleStatus.REJECTED or next_ == FeatureViewBundleStatus.WITHDRAWN
            case FeatureViewBundleStatus.REJECTED:
                return next_ == FeatureViewBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: FeatureViewBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.window_days) - self.sample_rate, 2)

    def copy(self) -> FeatureViewBundle:
        return FeatureViewBundle(
            code=self.code,
            name=self.name,
            locale=self.locale,
            checksum=self.checksum,
            window_days=self.window_days,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_feature_view_bundle(code: str, name: str) -> FeatureViewBundle:
    """Starts a feature view bundle in status proposed."""
    return FeatureViewBundle(
        code=code,
        name=name,
        locale="",
        checksum="",
        window_days=0,
        sample_rate=0.0,
        status=FeatureViewBundleStatus.PROPOSED,
    )


class FeatureViewBundleStore(Protocol):
    """Keeps feature view bundles by code."""

    def find(self, code: str) -> FeatureViewBundle | None: ...

    def save(self, item: FeatureViewBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewBundle]: ...


@dataclass
class MemoryFeatureViewBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewBundle]
    order: list[str]

    def find(self, code: str) -> FeatureViewBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewBundle) -> None:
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

    def list(self) -> list[FeatureViewBundle]:
        out: list[FeatureViewBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_bundle_store() -> FeatureViewBundleStore:
    return MemoryFeatureViewBundleStore(items={}, order=[])


@dataclass
class CachedFeatureViewBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewBundleStore
    entries: dict[str, FeatureViewBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewBundle]:
        return self.inner.list()


def new_cached_feature_view_bundle_store(
    inner: MemoryFeatureViewBundleStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewBundleStore:
    return CachedFeatureViewBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewBundleQuery:
    """Selects feature view bundles. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewBundle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewBundle]) -> list[FeatureViewBundle]:
        matched: list[FeatureViewBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_bundles(
    store: FeatureViewBundleStore,
    query: FeatureViewBundleQuery,
) -> list[FeatureViewBundle]:
    return query.apply(store.list())


class FeatureViewBundleFactor(Protocol):
    """One step of the feature view bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewBundle, value: float) -> float: ...


@dataclass
class CapFeatureViewBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFeatureViewBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFeatureViewBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleFeatureViewBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: FeatureViewBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FeatureViewBundleEngine:
    """Runs the feature view bundle steps in order and keeps a trace of each."""

    steps: list[FeatureViewBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewBundle) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[FeatureViewBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_bundle_engine(flags: Registry) -> FeatureViewBundleEngine:
    return FeatureViewBundleEngine(
        steps=[CapFeatureViewBundleAdjuster(cap=34809.0), FlaggedFeatureViewBundleAdjuster(flags=flags, flag="feature-view-bundle-pending", percent=-2.3), RoundingFeatureViewBundleAdjuster(step=1.0), LocaleFeatureViewBundleAdjuster(factors={"retail": 0.95, "south": 0.83})],
        trace=[],
        floor=1.8,
        ceiling=63354.0,
    )


@dataclass
class FeatureViewBundleView:
    """How screens and exports show a feature view bundle."""

    code_text: str
    name_text: str
    locale: str
    checksum: str
    window_days: str
    sample_rate: str
    status_label: str


def to_feature_view_bundle_view(item: FeatureViewBundle) -> FeatureViewBundleView:
    return FeatureViewBundleView(
        code_text=item.code,
        name_text=item.name,
        locale=truncate(item.locale, 64),
        checksum=truncate(item.checksum, 80),
        window_days=str(item.window_days),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_bundle_views(items: list[FeatureViewBundle]) -> list[FeatureViewBundleView]:
    views: list[FeatureViewBundleView] = []
    for item in items:
        views.append(to_feature_view_bundle_view(item))
    return views


def sum_feature_view_bundle_view(view: FeatureViewBundleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_window_days) + parsed_sample_rate


def feature_view_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33397.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33397.0:
            break
        spent += amount
        accepted += 1
    return accepted


def feature_view_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_feature_view_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def feature_view_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
