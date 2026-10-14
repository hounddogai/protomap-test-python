"""Metric requests: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.ledger.metric_review import MetricReview, normalize_metric_review_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricRequestStatus(StrEnum):
    """Where a metric request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricRequest:
    """A metric request. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    summary: str
    maximum: float
    tags: list[str]
    accuracy: float
    phone: str
    sequence: int
    status: MetricRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricRequestStatus) -> bool:
        match self.status:
            case MetricRequestStatus.IDLE:
                match next_:
                    case MetricRequestStatus.READY:
                        return True
                return False
            case MetricRequestStatus.WARMING:
                match next_:
                    case MetricRequestStatus.READY | MetricRequestStatus.STOPPED:
                        return True
                return False
            case MetricRequestStatus.READY:
                return next_ == MetricRequestStatus.DRAINING or next_ == MetricRequestStatus.STOPPED
            case MetricRequestStatus.DRAINING:
                return next_ == MetricRequestStatus.STOPPED
        return False

    def move_to(self, next_: MetricRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'metric request'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(self.maximum + float(self.window_days), 2)

    def copy(self) -> MetricRequest:
        return MetricRequest(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            summary=self.summary,
            maximum=self.maximum,
            tags=self.tags,
            accuracy=self.accuracy,
            phone=self.phone,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_request(code: str, name: str) -> MetricRequest:
    """Starts a metric request in status idle."""
    return MetricRequest(
        code=code,
        name=name,
        window_days=0,
        summary="",
        maximum=0.0,
        tags=[],
        accuracy=0.0,
        phone="",
        sequence=0,
        status=MetricRequestStatus.IDLE,
    )


class MetricRequestStore(Protocol):
    """Keeps metric requests by code."""

    def find(self, code: str) -> MetricRequest | None: ...

    def save(self, item: MetricRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricRequest]: ...


@dataclass
class MemoryMetricRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricRequest]
    order: list[str]

    def find(self, code: str) -> MetricRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricRequest) -> None:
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

    def list(self) -> list[MetricRequest]:
        out: list[MetricRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_request_store() -> MetricRequestStore:
    return MemoryMetricRequestStore(items={}, order=[])


@dataclass
class CachedMetricRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricRequestStore
    entries: dict[str, MetricRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricRequest]:
        return self.inner.list()


def new_cached_metric_request_store(inner: MemoryMetricRequestStore, ttl: int, clock: Clock) -> MetricRequestStore:
    return CachedMetricRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricRequestQuery:
    """Selects metric requests. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricRequest]) -> list[MetricRequest]:
        matched: list[MetricRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_requests(store: MetricRequestStore, query: MetricRequestQuery) -> list[MetricRequest]:
    return query.apply(store.list())


@dataclass
class MetricRequestView:
    """How screens and exports show a metric request."""

    code_text: str
    name_text: str
    window_days: str
    summary_text: str
    maximum: str
    accuracy: str
    phone_text: str
    sequence: str
    status_label: str


def to_metric_request_view(item: MetricRequest) -> MetricRequestView:
    return MetricRequestView(
        code_text=item.code,
        name_text=item.name,
        window_days=str(item.window_days),
        summary_text=truncate(item.summary, 40),
        maximum=format(item.maximum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        phone_text=item.phone,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_metric_request_views(items: list[MetricRequest]) -> list[MetricRequestView]:
    views: list[MetricRequestView] = []
    for item in items:
        views.append(to_metric_request_view(item))
    return views


def sum_metric_request_view(view: MetricRequestView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_maximum = float(view.maximum)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_window_days) + parsed_maximum + parsed_accuracy


def probe_metric_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def metric_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_metric_request(score: float) -> str:
    """Names the band a metric request score falls in."""
    if score < 5.9:
        return "watch"
    if score < 12.1:
        return "critical"
    return "ok"


def summarize_metric_reviews_for_request(items: list[MetricReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_metric_requests_from_review(items: list[MetricReview]) -> list[MetricRequest]:
    out: list[MetricRequest] = []
    for item in items:
        derived = new_metric_request(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_metric_request(item: MetricRequest) -> str:
    return normalize_metric_review_code(item.code)
