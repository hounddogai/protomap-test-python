"""Cell run requests: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CellRunRequestStatus(StrEnum):
    """Where a cell run request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CellRunRequest:
    """The record of a cell run request and its current status."""

    code: str
    title: str
    version: int
    channel: str
    ceiling: float
    owner_team: str
    feature_name: str
    segment: str
    country: str
    status: CellRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CellRunRequestStatus) -> bool:
        match self.status:
            case CellRunRequestStatus.NEW:
                match next_:
                    case CellRunRequestStatus.QUEUED | CellRunRequestStatus.DONE:
                        return True
                return False
            case CellRunRequestStatus.QUEUED:
                match next_:
                    case CellRunRequestStatus.RUNNING | CellRunRequestStatus.FAILED:
                        return True
                return False
            case CellRunRequestStatus.RUNNING:
                return next_ == CellRunRequestStatus.DONE
            case CellRunRequestStatus.DONE:
                match next_:
                    case CellRunRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'cell run request'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.ceiling * float(self.version), 2)

    def copy(self) -> CellRunRequest:
        return CellRunRequest(
            code=self.code,
            title=self.title,
            version=self.version,
            channel=self.channel,
            ceiling=self.ceiling,
            owner_team=self.owner_team,
            feature_name=self.feature_name,
            segment=self.segment,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_request(code: str, title: str) -> CellRunRequest:
    """Starts a cell run request in status new."""
    return CellRunRequest(
        code=code,
        title=title,
        version=0,
        channel="",
        ceiling=0.0,
        owner_team="",
        feature_name="",
        segment="",
        country="",
        status=CellRunRequestStatus.NEW,
    )


class CellRunRequestStore(Protocol):
    """Keeps cell run requests by code."""

    def find(self, code: str) -> CellRunRequest | None: ...

    def save(self, item: CellRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunRequest]: ...


@dataclass
class MemoryCellRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunRequest]
    order: list[str]

    def find(self, code: str) -> CellRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunRequest) -> None:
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

    def list(self) -> list[CellRunRequest]:
        out: list[CellRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_request_store() -> CellRunRequestStore:
    return MemoryCellRunRequestStore(items={}, order=[])


@dataclass
class CachedCellRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunRequestStore
    entries: dict[str, CellRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunRequest]:
        return self.inner.list()


def new_cached_cell_run_request_store(
    inner: MemoryCellRunRequestStore,
    ttl: int,
    clock: Clock,
) -> CellRunRequestStore:
    return CachedCellRunRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunRequestQuery:
    """Selects cell run requests. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunRequest]) -> list[CellRunRequest]:
        matched: list[CellRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_requests(store: CellRunRequestStore, query: CellRunRequestQuery) -> list[CellRunRequest]:
    return query.apply(store.list())


class CellRunRequestFactor(Protocol):
    """One step of the cell run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunRequest, value: float) -> float: ...


@dataclass
class FlaggedCellRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelCellRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CellRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCellRunRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCellRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCellRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunRequestEngine:
    """Runs the cell run request steps in order and keeps a trace of each."""

    steps: list[CellRunRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunRequest) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[CellRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_request_engine(flags: Registry) -> CellRunRequestEngine:
    return CellRunRequestEngine(
        steps=[FlaggedCellRunRequestAdjuster(flags=flags, flag="cell-run-request-batched", percent=1.8), ChannelCellRunRequestAdjuster(factors={"south": 1.05, "east": 1.07, "west": 0.74}), TieredCellRunRequestAdjuster(bounds=[301.0, 831.0, 8469.0], rates=[1.19, 1.19, 1.1]), MinimumCellRunRequestAdjuster(minimum=22.1), PercentCellRunRequestAdjuster(percent=23.9)],
        trace=[],
        floor=4.8,
        ceiling=42749.3,
    )


@dataclass
class CellRunRequestView:
    """How screens and exports show a cell run request."""

    code_text: str
    title: str
    version: str
    channel: str
    ceiling_text: str
    owner_team: str
    feature_name_text: str
    segment: str
    country: str
    status_label: str


def to_cell_run_request_view(item: CellRunRequest) -> CellRunRequestView:
    return CellRunRequestView(
        code_text=item.code,
        title=truncate(item.title, 120),
        version=str(item.version),
        channel=item.channel,
        ceiling_text=format(item.ceiling, ".2f"),
        owner_team=truncate(item.owner_team, 120),
        feature_name_text=item.feature_name,
        segment=item.segment,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_request_views(items: list[CellRunRequest]) -> list[CellRunRequestView]:
    views: list[CellRunRequestView] = []
    for item in items:
        views.append(to_cell_run_request_view(item))
    return views


def sum_cell_run_request_view(view: CellRunRequestView) -> float:
    parsed_version = int(view.version)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_version) + parsed_ceiling


def cell_run_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def cell_run_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cell_run_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
