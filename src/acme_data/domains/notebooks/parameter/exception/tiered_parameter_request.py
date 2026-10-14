"""Tiered parameter requests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredParameterRequestStatus(StrEnum):
    """Where a tiered parameter request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredParameterRequest:
    """The record of a tiered parameter request and its current status."""

    code: str
    label: str
    model_id: str
    summary: str
    visible: bool
    locale: str
    discount: float
    status: TieredParameterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterRequestStatus) -> bool:
        match self.status:
            case TieredParameterRequestStatus.OPEN:
                return next_ == TieredParameterRequestStatus.REOPENED or next_ == TieredParameterRequestStatus.ARCHIVED
            case TieredParameterRequestStatus.IN_REVIEW:
                return next_ == TieredParameterRequestStatus.ARCHIVED
            case TieredParameterRequestStatus.RESOLVED:
                match next_:
                    case TieredParameterRequestStatus.REOPENED | TieredParameterRequestStatus.ARCHIVED:
                        return True
                return False
            case TieredParameterRequestStatus.REOPENED:
                return next_ == TieredParameterRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredParameterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered parameter request'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> TieredParameterRequest:
        return TieredParameterRequest(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            summary=self.summary,
            visible=self.visible,
            locale=self.locale,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_parameter_request(code: str, label: str) -> TieredParameterRequest:
    """Starts a tiered parameter request in status open."""
    return TieredParameterRequest(
        code=code,
        label=label,
        model_id="",
        summary="",
        visible=False,
        locale="",
        discount=0.0,
        status=TieredParameterRequestStatus.OPEN,
    )


class TieredParameterRequestStore(Protocol):
    """Keeps tiered parameter requests by code."""

    def find(self, code: str) -> TieredParameterRequest | None: ...

    def save(self, item: TieredParameterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterRequest]: ...


@dataclass
class MemoryTieredParameterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterRequest]
    order: list[str]

    def find(self, code: str) -> TieredParameterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterRequest) -> None:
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

    def list(self) -> list[TieredParameterRequest]:
        out: list[TieredParameterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_request_store() -> TieredParameterRequestStore:
    return MemoryTieredParameterRequestStore(items={}, order=[])


@dataclass
class CachedTieredParameterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterRequestStore
    entries: dict[str, TieredParameterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterRequest]:
        return self.inner.list()


def new_cached_tiered_parameter_request_store(
    inner: MemoryTieredParameterRequestStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterRequestStore:
    return CachedTieredParameterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterRequestQuery:
    """Selects tiered parameter requests. Empty fields match all."""

    locale: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterRequest]) -> list[TieredParameterRequest]:
        matched: list[TieredParameterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_requests(
    store: TieredParameterRequestStore,
    query: TieredParameterRequestQuery,
) -> list[TieredParameterRequest]:
    return query.apply(store.list())


class TieredParameterRequestModifier(Protocol):
    """One step of the tiered parameter request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredParameterRequest, value: float) -> float: ...


@dataclass
class TieredTieredParameterRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredParameterRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredParameterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredParameterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredParameterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredParameterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredParameterRequestEngine:
    """Runs the tiered parameter request steps in order and keeps a trace of each."""

    steps: list[TieredParameterRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredParameterRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredParameterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_parameter_request_engine() -> TieredParameterRequestEngine:
    return TieredParameterRequestEngine(
        steps=[TieredTieredParameterRequestAdjuster(bounds=[255.0, 5159.0, 5898.0], rates=[1.02, 0.99, 0.8]), CapTieredParameterRequestAdjuster(cap=43875.0), RoundingTieredParameterRequestAdjuster(step=5.0)],
        trace=[],
        floor=3.2,
        ceiling=57716.2,
    )


@dataclass
class TieredParameterRequestReport:
    """Totals of tiered parameter requests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_tiered_parameter_request_report(
    title: str,
    items: list[TieredParameterRequest],
    clock: Clock,
) -> TieredParameterRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredParameterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_parameter_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_parameter_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_parameter_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
