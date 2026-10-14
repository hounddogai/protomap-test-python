"""Adaptive connector reviews: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveConnectorReviewStatus(StrEnum):
    """Where a adaptive connector review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveConnectorReview:
    """The record of a adaptive connector review and its current status."""

    code: str
    label: str
    grace_days: int
    summary: str
    phone: str
    rate: float
    title: str
    batch_size: int
    status: AdaptiveConnectorReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConnectorReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConnectorReviewStatus) -> bool:
        match self.status:
            case AdaptiveConnectorReviewStatus.NEW:
                return next_ == AdaptiveConnectorReviewStatus.DONE or next_ == AdaptiveConnectorReviewStatus.FAILED
            case AdaptiveConnectorReviewStatus.QUEUED:
                return next_ == AdaptiveConnectorReviewStatus.RUNNING or next_ == AdaptiveConnectorReviewStatus.FAILED
            case AdaptiveConnectorReviewStatus.RUNNING:
                return next_ == AdaptiveConnectorReviewStatus.DONE
            case AdaptiveConnectorReviewStatus.DONE:
                match next_:
                    case AdaptiveConnectorReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConnectorReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive connector review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive connector review'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.batch_size) + float(self.grace_days), 2)

    def copy(self) -> AdaptiveConnectorReview:
        return AdaptiveConnectorReview(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            summary=self.summary,
            phone=self.phone,
            rate=self.rate,
            title=self.title,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_connector_review(code: str, label: str) -> AdaptiveConnectorReview:
    """Starts a adaptive connector review in status new."""
    return AdaptiveConnectorReview(
        code=code,
        label=label,
        grace_days=0,
        summary="",
        phone="",
        rate=0.0,
        title="",
        batch_size=0,
        status=AdaptiveConnectorReviewStatus.NEW,
    )


class AdaptiveConnectorReviewStore(Protocol):
    """Keeps adaptive connector reviews by code."""

    def find(self, code: str) -> AdaptiveConnectorReview | None: ...

    def save(self, item: AdaptiveConnectorReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveConnectorReview]: ...


@dataclass
class MemoryAdaptiveConnectorReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveConnectorReview]
    order: list[str]

    def find(self, code: str) -> AdaptiveConnectorReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveConnectorReview) -> None:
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

    def list(self) -> list[AdaptiveConnectorReview]:
        out: list[AdaptiveConnectorReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_connector_review_store() -> AdaptiveConnectorReviewStore:
    return MemoryAdaptiveConnectorReviewStore(items={}, order=[])


@dataclass
class CachedAdaptiveConnectorReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveConnectorReviewStore
    entries: dict[str, AdaptiveConnectorReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveConnectorReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveConnectorReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveConnectorReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveConnectorReview]:
        return self.inner.list()


def new_cached_adaptive_connector_review_store(
    inner: MemoryAdaptiveConnectorReviewStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveConnectorReviewStore:
    return CachedAdaptiveConnectorReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveConnectorReviewQuery:
    """Selects adaptive connector reviews. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveConnectorReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveConnectorReview]) -> list[AdaptiveConnectorReview]:
        matched: list[AdaptiveConnectorReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_connector_reviews(
    store: AdaptiveConnectorReviewStore,
    query: AdaptiveConnectorReviewQuery,
) -> list[AdaptiveConnectorReview]:
    return query.apply(store.list())


class AdaptiveConnectorReviewModifier(Protocol):
    """One step of the adaptive connector review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConnectorReview, value: float) -> float: ...


@dataclass
class TieredAdaptiveConnectorReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveConnectorReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveConnectorReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConnectorReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveConnectorReviewRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: AdaptiveConnectorReview, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class AdaptiveConnectorReviewEngine:
    """Runs the adaptive connector review steps in order and keeps a trace of each."""

    steps: list[AdaptiveConnectorReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveConnectorReview) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConnectorReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_connector_review_engine() -> AdaptiveConnectorReviewEngine:
    return AdaptiveConnectorReviewEngine(
        steps=[TieredAdaptiveConnectorReviewAdjuster(bounds=[5631.0, 7870.0, 8579.0], rates=[0.81, 0.85, 1.03]), PercentAdaptiveConnectorReviewAdjuster(percent=-0.4), AdaptiveConnectorReviewRateOffsetAdjuster(weight=1.51)],
        trace=[],
        floor=2.6,
        ceiling=22360.6,
    )


@dataclass
class AdaptiveConnectorReviewView:
    """How screens and exports show a adaptive connector review."""

    code_text: str
    label: str
    grace_days: str
    summary: str
    phone: str
    rate_text: str
    title_text: str
    batch_size: str
    status_label: str


def to_adaptive_connector_review_view(item: AdaptiveConnectorReview) -> AdaptiveConnectorReviewView:
    return AdaptiveConnectorReviewView(
        code_text=item.code,
        label=truncate(item.label, 120),
        grace_days=str(item.grace_days),
        summary=item.summary,
        phone=item.phone,
        rate_text=format(item.rate, ".2f"),
        title_text=item.title,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_connector_review_views(items: list[AdaptiveConnectorReview]) -> list[AdaptiveConnectorReviewView]:
    views: list[AdaptiveConnectorReviewView] = []
    for item in items:
        views.append(to_adaptive_connector_review_view(item))
    return views


def sum_adaptive_connector_review_view(view: AdaptiveConnectorReviewView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_rate = float(view.rate_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_grace_days) + parsed_rate + float(parsed_batch_size)


@dataclass
class AdaptiveConnectorReviewReport:
    """Totals of adaptive connector reviews by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_connector_review_report(
    title: str,
    items: list[AdaptiveConnectorReview],
    clock: Clock,
) -> AdaptiveConnectorReviewReport:
    groups: dict[str, list[AdaptiveConnectorReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveConnectorReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return AdaptiveConnectorReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_connector_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78864.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78864.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_connector_review(score: float) -> str:
    """Names the band a adaptive connector review score falls in."""
    if score < 32.3:
        return "medium"
    if score < 52.5:
        return "high"
    if score < 54.2:
        return "critical"
    if score < 60.0:
        return "ok"
    return "watch"


def probe_adaptive_connector_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-connector-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_connector_review_code(code: str) -> str:
    """Puts a adaptive connector review code in its canonical ACR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACR-"):
        return clean
    return f"ACR-{clean.replace(' ', '-')}"
