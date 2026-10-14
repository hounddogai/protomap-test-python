"""View digests: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewDigestStatus(StrEnum):
    """Where a view digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ViewDigest:
    """One view digest, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    quantity: int
    job_id: str
    status: ViewDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ViewDigestStatus) -> bool:
        match self.status:
            case ViewDigestStatus.NEW:
                return next_ == ViewDigestStatus.FAILED
            case ViewDigestStatus.QUEUED:
                match next_:
                    case ViewDigestStatus.DONE | ViewDigestStatus.FAILED:
                        return True
                return False
            case ViewDigestStatus.RUNNING:
                match next_:
                    case ViewDigestStatus.DONE | ViewDigestStatus.FAILED:
                        return True
                return False
            case ViewDigestStatus.DONE:
                match next_:
                    case ViewDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view digest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ViewDigest:
        return ViewDigest(
            code=self.code,
            title=self.title,
            locale=self.locale,
            quantity=self.quantity,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_view_digest(code: str, title: str) -> ViewDigest:
    """Starts a view digest in status new."""
    return ViewDigest(code=code, title=title, locale="", quantity=0, job_id="", status=ViewDigestStatus.NEW)


class ViewDigestStore(Protocol):
    """Keeps view digests by code."""

    def find(self, code: str) -> ViewDigest | None: ...

    def save(self, item: ViewDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewDigest]: ...


@dataclass
class MemoryViewDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewDigest]
    order: list[str]

    def find(self, code: str) -> ViewDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewDigest) -> None:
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

    def list(self) -> list[ViewDigest]:
        out: list[ViewDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_digest_store() -> ViewDigestStore:
    return MemoryViewDigestStore(items={}, order=[])


@dataclass
class CachedViewDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewDigestStore
    entries: dict[str, ViewDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewDigest]:
        return self.inner.list()


def new_cached_view_digest_store(inner: MemoryViewDigestStore, ttl: int, clock: Clock) -> ViewDigestStore:
    return CachedViewDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewDigestQuery:
    """Selects view digests. Empty fields match all."""

    locale: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewDigest]) -> list[ViewDigest]:
        matched: list[ViewDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_digests(store: ViewDigestStore, query: ViewDigestQuery) -> list[ViewDigest]:
    return query.apply(store.list())


class ViewDigestStep(Protocol):
    """One step of the view digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewDigest, value: float) -> float: ...


@dataclass
class FlaggedViewDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleViewDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ViewDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentViewDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredViewDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewDigestEngine:
    """Runs the view digest steps in order and keeps a trace of each."""

    steps: list[ViewDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ViewDigest) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ViewDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_view_digest_engine(flags: Registry) -> ViewDigestEngine:
    return ViewDigestEngine(
        steps=[FlaggedViewDigestAdjuster(flags=flags, flag="view-digest-pending", percent=6.2), LocaleViewDigestAdjuster(factors={"central": 1.37, "online": 0.82}), PercentViewDigestAdjuster(percent=-18.1), TieredViewDigestAdjuster(bounds=[1231.0, 9704.0], rates=[1.06, 1.07])],
        trace=[],
        floor=1.3,
        ceiling=38767.3,
    )


@dataclass
class ViewDigestView:
    """How screens and exports show a view digest."""

    code: str
    title: str
    locale: str
    quantity: str
    job_id: str
    status_label: str


def to_view_digest_view(item: ViewDigest) -> ViewDigestView:
    return ViewDigestView(
        code=item.code,
        title=item.title,
        locale=item.locale,
        quantity=str(item.quantity),
        job_id=truncate(item.job_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_view_digest_views(items: list[ViewDigest]) -> list[ViewDigestView]:
    views: list[ViewDigestView] = []
    for item in items:
        views.append(to_view_digest_view(item))
    return views


def sum_view_digest_view(view: ViewDigestView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class ViewDigestReport:
    """Totals of view digests by locale."""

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


def build_view_digest_report(title: str, items: list[ViewDigest], clock: Clock) -> ViewDigestReport:
    groups: dict[str, list[ViewDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_view_digest(score: float) -> str:
    """Names the band a view digest score falls in."""
    if score < 95.6:
        return "elevated"
    if score < 96.5:
        return "medium"
    return "high"


def merge_view_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
