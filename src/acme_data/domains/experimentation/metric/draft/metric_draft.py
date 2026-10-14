"""Metric drafts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class MetricDraftStatus(StrEnum):
    """Where a metric draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricDraft:
    """The record of a metric draft and its current status."""

    code: str
    name: str
    amount: float
    updated_at: int
    owner_team: str
    external_ref: str
    visible: bool
    status: MetricDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricDraftStatus) -> bool:
        match self.status:
            case MetricDraftStatus.REQUESTED:
                match next_:
                    case MetricDraftStatus.REVOKED | MetricDraftStatus.EXPIRED:
                        return True
                return False
            case MetricDraftStatus.GRANTED:
                match next_:
                    case MetricDraftStatus.REVOKED:
                        return True
                return False
            case MetricDraftStatus.REVOKED:
                return next_ == MetricDraftStatus.EXPIRED
        return False

    def move_to(self, next_: MetricDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'metric draft'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.updated_at) + self.amount, 2)

    def copy(self) -> MetricDraft:
        return MetricDraft(
            code=self.code,
            name=self.name,
            amount=self.amount,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_metric_draft(code: str, name: str) -> MetricDraft:
    """Starts a metric draft in status requested."""
    return MetricDraft(
        code=code,
        name=name,
        amount=0.0,
        updated_at=0,
        owner_team="",
        external_ref="",
        visible=False,
        status=MetricDraftStatus.REQUESTED,
    )


class MetricDraftStore(Protocol):
    """Keeps metric drafts by code."""

    def find(self, code: str) -> MetricDraft | None: ...

    def save(self, item: MetricDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricDraft]: ...


@dataclass
class MemoryMetricDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricDraft]
    order: list[str]

    def find(self, code: str) -> MetricDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricDraft) -> None:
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

    def list(self) -> list[MetricDraft]:
        out: list[MetricDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_draft_store() -> MetricDraftStore:
    return MemoryMetricDraftStore(items={}, order=[])


@dataclass
class CachedMetricDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricDraftStore
    entries: dict[str, MetricDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricDraft]:
        return self.inner.list()


def new_cached_metric_draft_store(inner: MemoryMetricDraftStore, ttl: int, clock: Clock) -> MetricDraftStore:
    return CachedMetricDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricDraftQuery:
    """Selects metric drafts. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricDraft]) -> list[MetricDraft]:
        matched: list[MetricDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_drafts(store: MetricDraftStore, query: MetricDraftQuery) -> list[MetricDraft]:
    return query.apply(store.list())


class MetricDraftStep(Protocol):
    """One step of the metric draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricDraft, value: float) -> float: ...


@dataclass
class TieredMetricDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamMetricDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: MetricDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMetricDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMetricDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricDraftAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: MetricDraft, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class FlaggedMetricDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricDraftEngine:
    """Runs the metric draft steps in order and keeps a trace of each."""

    steps: list[MetricDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricDraft) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[MetricDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_draft_engine(flags: Registry) -> MetricDraftEngine:
    return MetricDraftEngine(
        steps=[TieredMetricDraftAdjuster(bounds=[1129.0, 4234.0], rates=[1.12, 0.91]), OwnerTeamMetricDraftAdjuster(factors={"south": 1.38}), CapMetricDraftAdjuster(cap=46081.0), PercentMetricDraftAdjuster(percent=16.0), MetricDraftAmountOffsetAdjuster(weight=1.71), FlaggedMetricDraftAdjuster(flags=flags, flag="metric-draft-global", percent=1.9)],
        trace=[],
        floor=4.2,
        ceiling=85378.6,
    )


@dataclass
class MetricDraftView:
    """How screens and exports show a metric draft."""

    code: str
    name_text: str
    amount: str
    updated_at_text: str
    owner_team: str
    external_ref: str
    visible: str
    status_label: str


def to_metric_draft_view(item: MetricDraft) -> MetricDraftView:
    return MetricDraftView(
        code=item.code,
        name_text=truncate(item.name, 120),
        amount=format(item.amount, ".2f"),
        updated_at_text=str(item.updated_at),
        owner_team=item.owner_team,
        external_ref=item.external_ref,
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_metric_draft_views(items: list[MetricDraft]) -> list[MetricDraftView]:
    views: list[MetricDraftView] = []
    for item in items:
        views.append(to_metric_draft_view(item))
    return views


def sum_metric_draft_view(view: MetricDraftView) -> float:
    parsed_amount = float(view.amount)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_amount + float(parsed_updated_at)


def metric_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51460.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51460.0:
            break
        spent += amount
        accepted += 1
    return accepted


def metric_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_metric_draft_code(code: str) -> str:
    """Puts a metric draft code in its canonical MD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MD-"):
        return clean
    return f"MD-{clean.replace(' ', '-')}"


def metric_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
