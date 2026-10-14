"""Tiered shadow bundles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredShadowBundleStatus(StrEnum):
    """Where a tiered shadow bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredShadowBundle:
    """A tiered shadow bundle as the shadow team keeps it."""

    code: str
    title: str
    pinned: bool
    ceiling: float
    attributes: dict[str, str]
    threshold: float
    visible: bool
    row_count: int
    status: TieredShadowBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredShadowBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredShadowBundleStatus) -> bool:
        match self.status:
            case TieredShadowBundleStatus.CREATED:
                match next_:
                    case TieredShadowBundleStatus.PUBLISHED | TieredShadowBundleStatus.RETIRED:
                        return True
                return False
            case TieredShadowBundleStatus.VALIDATED:
                return next_ == TieredShadowBundleStatus.PUBLISHED
            case TieredShadowBundleStatus.PUBLISHED:
                return next_ == TieredShadowBundleStatus.RETIRED
        return False

    def move_to(self, next_: TieredShadowBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered shadow bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.threshold + float(self.row_count), 2)

    def copy(self) -> TieredShadowBundle:
        return TieredShadowBundle(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            ceiling=self.ceiling,
            attributes=self.attributes,
            threshold=self.threshold,
            visible=self.visible,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_shadow_bundle(code: str, title: str) -> TieredShadowBundle:
    """Starts a tiered shadow bundle in status created."""
    return TieredShadowBundle(
        code=code,
        title=title,
        pinned=False,
        ceiling=0.0,
        attributes={},
        threshold=0.0,
        visible=False,
        row_count=0,
        status=TieredShadowBundleStatus.CREATED,
    )


class TieredShadowBundleStore(Protocol):
    """Keeps tiered shadow bundles by code."""

    def find(self, code: str) -> TieredShadowBundle | None: ...

    def save(self, item: TieredShadowBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredShadowBundle]: ...


@dataclass
class MemoryTieredShadowBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredShadowBundle]
    order: list[str]

    def find(self, code: str) -> TieredShadowBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredShadowBundle) -> None:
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

    def list(self) -> list[TieredShadowBundle]:
        out: list[TieredShadowBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_shadow_bundle_store() -> TieredShadowBundleStore:
    return MemoryTieredShadowBundleStore(items={}, order=[])


@dataclass
class CachedTieredShadowBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredShadowBundleStore
    entries: dict[str, TieredShadowBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredShadowBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredShadowBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredShadowBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredShadowBundle]:
        return self.inner.list()


def new_cached_tiered_shadow_bundle_store(
    inner: MemoryTieredShadowBundleStore,
    ttl: int,
    clock: Clock,
) -> TieredShadowBundleStore:
    return CachedTieredShadowBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredShadowBundleQuery:
    """Selects tiered shadow bundles. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredShadowBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredShadowBundle]) -> list[TieredShadowBundle]:
        matched: list[TieredShadowBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_shadow_bundles(
    store: TieredShadowBundleStore,
    query: TieredShadowBundleQuery,
) -> list[TieredShadowBundle]:
    return query.apply(store.list())


class TieredShadowBundleStep(Protocol):
    """One step of the tiered shadow bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredShadowBundle, value: float) -> float: ...


@dataclass
class TitleTieredShadowBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredShadowBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredShadowBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredShadowBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredShadowBundleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: TieredShadowBundle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class MinimumTieredShadowBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredShadowBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTieredShadowBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredShadowBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredShadowBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredShadowBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowBundleEngine:
    """Runs the tiered shadow bundle steps in order and keeps a trace of each."""

    steps: list[TieredShadowBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredShadowBundle) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredShadowBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_shadow_bundle_engine() -> TieredShadowBundleEngine:
    return TieredShadowBundleEngine(
        steps=[TitleTieredShadowBundleAdjuster(factors={"west": 1.17, "central": 1.18, "retail": 1.18}), TieredTieredShadowBundleAdjuster(bounds=[66.0, 8682.0, 9664.0], rates=[1.19, 0.85, 0.94]), TieredShadowBundleThresholdOffsetAdjuster(weight=1.6), MinimumTieredShadowBundleAdjuster(minimum=10.6), RoundingTieredShadowBundleAdjuster(step=1.0), PercentTieredShadowBundleAdjuster(percent=8.4)],
        trace=[],
        floor=2.7,
        ceiling=91353.1,
    )


@dataclass
class TieredShadowBundleView:
    """How screens and exports show a tiered shadow bundle."""

    code: str
    title: str
    pinned_text: str
    ceiling_text: str
    threshold_text: str
    visible_text: str
    row_count_text: str
    status_label: str


def to_tiered_shadow_bundle_view(item: TieredShadowBundle) -> TieredShadowBundleView:
    return TieredShadowBundleView(
        code=item.code,
        title=item.title,
        pinned_text=f"{item.pinned}",
        ceiling_text=format(item.ceiling, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        visible_text=f"{item.visible}",
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_shadow_bundle_views(items: list[TieredShadowBundle]) -> list[TieredShadowBundleView]:
    views: list[TieredShadowBundleView] = []
    for item in items:
        views.append(to_tiered_shadow_bundle_view(item))
    return views


def sum_tiered_shadow_bundle_view(view: TieredShadowBundleView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_threshold = float(view.threshold_text)
    parsed_row_count = int(view.row_count_text)
    return parsed_ceiling + parsed_threshold + float(parsed_row_count)


def normalize_tiered_shadow_bundle_code(code: str) -> str:
    """Puts a tiered shadow bundle code in its canonical TSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSB-"):
        return clean
    return f"TSB-{clean.replace(' ', '-')}"


def tiered_shadow_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def tiered_shadow_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66119.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66119.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_shadow_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
