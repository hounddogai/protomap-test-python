"""Scheduled exposure bundles: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledExposureBundleStatus(StrEnum):
    """Where a scheduled exposure bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledExposureBundle:
    """A scheduled exposure bundle as the exposure team keeps it."""

    code: str
    title: str
    locale: str
    approved: bool
    ends_at: int
    accuracy: float
    status: ScheduledExposureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExposureBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExposureBundleStatus) -> bool:
        match self.status:
            case ScheduledExposureBundleStatus.CREATED:
                match next_:
                    case ScheduledExposureBundleStatus.VALIDATED | ScheduledExposureBundleStatus.PUBLISHED:
                        return True
                return False
            case ScheduledExposureBundleStatus.VALIDATED:
                return next_ == ScheduledExposureBundleStatus.PUBLISHED or next_ == ScheduledExposureBundleStatus.RETIRED
            case ScheduledExposureBundleStatus.PUBLISHED:
                match next_:
                    case ScheduledExposureBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledExposureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled exposure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.accuracy + float(self.ends_at), 2)

    def copy(self) -> ScheduledExposureBundle:
        return ScheduledExposureBundle(
            code=self.code,
            title=self.title,
            locale=self.locale,
            approved=self.approved,
            ends_at=self.ends_at,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_exposure_bundle(code: str, title: str) -> ScheduledExposureBundle:
    """Starts a scheduled exposure bundle in status created."""
    return ScheduledExposureBundle(
        code=code,
        title=title,
        locale="",
        approved=False,
        ends_at=0,
        accuracy=0.0,
        status=ScheduledExposureBundleStatus.CREATED,
    )


class ScheduledExposureBundleStore(Protocol):
    """Keeps scheduled exposure bundles by code."""

    def find(self, code: str) -> ScheduledExposureBundle | None: ...

    def save(self, item: ScheduledExposureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExposureBundle]: ...


@dataclass
class MemoryScheduledExposureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExposureBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledExposureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExposureBundle) -> None:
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

    def list(self) -> list[ScheduledExposureBundle]:
        out: list[ScheduledExposureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_exposure_bundle_store() -> ScheduledExposureBundleStore:
    return MemoryScheduledExposureBundleStore(items={}, order=[])


@dataclass
class CachedScheduledExposureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExposureBundleStore
    entries: dict[str, ScheduledExposureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExposureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExposureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExposureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExposureBundle]:
        return self.inner.list()


def new_cached_scheduled_exposure_bundle_store(
    inner: MemoryScheduledExposureBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExposureBundleStore:
    return CachedScheduledExposureBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExposureBundleQuery:
    """Selects scheduled exposure bundles. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExposureBundle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExposureBundle]) -> list[ScheduledExposureBundle]:
        matched: list[ScheduledExposureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_exposure_bundles(
    store: ScheduledExposureBundleStore,
    query: ScheduledExposureBundleQuery,
) -> list[ScheduledExposureBundle]:
    return query.apply(store.list())


@dataclass
class ScheduledExposureBundleView:
    """How screens and exports show a scheduled exposure bundle."""

    code: str
    title: str
    locale: str
    approved: str
    ends_at_text: str
    accuracy: str
    status_label: str


def to_scheduled_exposure_bundle_view(item: ScheduledExposureBundle) -> ScheduledExposureBundleView:
    return ScheduledExposureBundleView(
        code=item.code,
        title=truncate(item.title, 40),
        locale=truncate(item.locale, 40),
        approved=f"{item.approved}",
        ends_at_text=str(item.ends_at),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_exposure_bundle_views(items: list[ScheduledExposureBundle]) -> list[ScheduledExposureBundleView]:
    views: list[ScheduledExposureBundleView] = []
    for item in items:
        views.append(to_scheduled_exposure_bundle_view(item))
    return views


def sum_scheduled_exposure_bundle_view(view: ScheduledExposureBundleView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_ends_at) + parsed_accuracy


@dataclass
class ScheduledExposureBundleReport:
    """Totals of scheduled exposure bundles by locale."""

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


def build_scheduled_exposure_bundle_report(
    title: str,
    items: list[ScheduledExposureBundle],
    clock: Clock,
) -> ScheduledExposureBundleReport:
    groups: dict[str, list[ScheduledExposureBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledExposureBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ScheduledExposureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_exposure_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_scheduled_exposure_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-exposure-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_exposure_bundle_code(code: str) -> str:
    """Puts a scheduled exposure bundle code in its canonical SEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEB-"):
        return clean
    return f"SEB-{clean.replace(' ', '-')}"


def scheduled_exposure_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
