"""Regional sync run scores: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalSyncRunScoreStatus(StrEnum):
    """Where a regional sync run score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalSyncRunScore:
    """One regional sync run score, with what the planners need to act on it."""

    code: str
    label: str
    feature_name: str
    discount: float
    description: str
    notes: str
    external_ref: str
    job_id: str
    status: RegionalSyncRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSyncRunScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalSyncRunScoreStatus) -> bool:
        match self.status:
            case RegionalSyncRunScoreStatus.REQUESTED:
                match next_:
                    case RegionalSyncRunScoreStatus.GRANTED | RegionalSyncRunScoreStatus.REVOKED:
                        return True
                return False
            case RegionalSyncRunScoreStatus.GRANTED:
                return next_ == RegionalSyncRunScoreStatus.EXPIRED
            case RegionalSyncRunScoreStatus.REVOKED:
                return next_ == RegionalSyncRunScoreStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalSyncRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional sync run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional sync run score'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> RegionalSyncRunScore:
        return RegionalSyncRunScore(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            discount=self.discount,
            description=self.description,
            notes=self.notes,
            external_ref=self.external_ref,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_sync_run_score(code: str, label: str) -> RegionalSyncRunScore:
    """Starts a regional sync run score in status requested."""
    return RegionalSyncRunScore(
        code=code,
        label=label,
        feature_name="",
        discount=0.0,
        description="",
        notes="",
        external_ref="",
        job_id="",
        status=RegionalSyncRunScoreStatus.REQUESTED,
    )


class RegionalSyncRunScoreStore(Protocol):
    """Keeps regional sync run scores by code."""

    def find(self, code: str) -> RegionalSyncRunScore | None: ...

    def save(self, item: RegionalSyncRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSyncRunScore]: ...


@dataclass
class MemoryRegionalSyncRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSyncRunScore]
    order: list[str]

    def find(self, code: str) -> RegionalSyncRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSyncRunScore) -> None:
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

    def list(self) -> list[RegionalSyncRunScore]:
        out: list[RegionalSyncRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_sync_run_score_store() -> RegionalSyncRunScoreStore:
    return MemoryRegionalSyncRunScoreStore(items={}, order=[])


@dataclass
class CachedRegionalSyncRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSyncRunScoreStore
    entries: dict[str, RegionalSyncRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSyncRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSyncRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSyncRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSyncRunScore]:
        return self.inner.list()


def new_cached_regional_sync_run_score_store(
    inner: MemoryRegionalSyncRunScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalSyncRunScoreStore:
    return CachedRegionalSyncRunScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSyncRunScoreQuery:
    """Selects regional sync run scores. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSyncRunScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSyncRunScore]) -> list[RegionalSyncRunScore]:
        matched: list[RegionalSyncRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_sync_run_scores(
    store: RegionalSyncRunScoreStore,
    query: RegionalSyncRunScoreQuery,
) -> list[RegionalSyncRunScore]:
    return query.apply(store.list())


class RegionalSyncRunScoreStep(Protocol):
    """One step of the regional sync run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSyncRunScore, value: float) -> float: ...


@dataclass
class TieredRegionalSyncRunScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalSyncRunScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalSyncRunScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSyncRunScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRegionalSyncRunScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalSyncRunScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalSyncRunScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSyncRunScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalSyncRunScoreDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: RegionalSyncRunScore, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RegionalSyncRunScoreEngine:
    """Runs the regional sync run score steps in order and keeps a trace of each."""

    steps: list[RegionalSyncRunScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalSyncRunScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalSyncRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_sync_run_score_engine() -> RegionalSyncRunScoreEngine:
    return RegionalSyncRunScoreEngine(
        steps=[TieredRegionalSyncRunScoreAdjuster(bounds=[1491.0, 8439.0], rates=[1.08, 1.01]), PercentRegionalSyncRunScoreAdjuster(percent=-10.9), LabelRegionalSyncRunScoreAdjuster(factors={"south": 0.92, "west": 0.87}), RoundingRegionalSyncRunScoreAdjuster(step=0.5), RegionalSyncRunScoreDiscountOffsetAdjuster(weight=0.54)],
        trace=[],
        floor=1.3,
        ceiling=89229.6,
    )


@dataclass
class RegionalSyncRunScoreView:
    """How screens and exports show a regional sync run score."""

    code: str
    label_text: str
    feature_name_text: str
    discount: str
    description: str
    notes: str
    external_ref_text: str
    job_id: str
    status_label: str


def to_regional_sync_run_score_view(item: RegionalSyncRunScore) -> RegionalSyncRunScoreView:
    return RegionalSyncRunScoreView(
        code=item.code,
        label_text=truncate(item.label, 40),
        feature_name_text=item.feature_name,
        discount=format(item.discount, ".2f"),
        description=truncate(item.description, 120),
        notes=item.notes,
        external_ref_text=truncate(item.external_ref, 40),
        job_id=truncate(item.job_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_regional_sync_run_score_views(items: list[RegionalSyncRunScore]) -> list[RegionalSyncRunScoreView]:
    views: list[RegionalSyncRunScoreView] = []
    for item in items:
        views.append(to_regional_sync_run_score_view(item))
    return views


def sum_regional_sync_run_score_view(view: RegionalSyncRunScoreView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


def regional_sync_run_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_regional_sync_run_score_code(code: str) -> str:
    """Puts a regional sync run score code in its canonical RSRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSRS-"):
        return clean
    return f"RSRS-{clean.replace(' ', '-')}"
