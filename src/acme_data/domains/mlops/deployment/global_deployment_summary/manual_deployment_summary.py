"""Manual deployment summaries: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ManualDeploymentSummaryStatus(StrEnum):
    """Where a manual deployment summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualDeploymentSummary:
    """One manual deployment summary, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    ends_at: int
    version: int
    starts_at: int
    watermark: int
    approved: bool
    name: str
    title: str
    locale: str
    status: ManualDeploymentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeploymentSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualDeploymentSummaryStatus) -> bool:
        match self.status:
            case ManualDeploymentSummaryStatus.NEW:
                return next_ == ManualDeploymentSummaryStatus.QUEUED
            case ManualDeploymentSummaryStatus.QUEUED:
                return next_ == ManualDeploymentSummaryStatus.DONE or next_ == ManualDeploymentSummaryStatus.FAILED
            case ManualDeploymentSummaryStatus.RUNNING:
                match next_:
                    case ManualDeploymentSummaryStatus.DONE:
                        return True
                return False
            case ManualDeploymentSummaryStatus.DONE:
                match next_:
                    case ManualDeploymentSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDeploymentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual deployment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'manual deployment summary'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.version) + float(self.watermark), 2)

    def copy(self) -> ManualDeploymentSummary:
        return ManualDeploymentSummary(
            code=self.code,
            label=self.label,
            drift=self.drift,
            ends_at=self.ends_at,
            version=self.version,
            starts_at=self.starts_at,
            watermark=self.watermark,
            approved=self.approved,
            name=self.name,
            title=self.title,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_deployment_summary(code: str, label: str) -> ManualDeploymentSummary:
    """Starts a manual deployment summary in status new."""
    return ManualDeploymentSummary(
        code=code,
        label=label,
        drift=0.0,
        ends_at=0,
        version=0,
        starts_at=0,
        watermark=0,
        approved=False,
        name="",
        title="",
        locale="",
        status=ManualDeploymentSummaryStatus.NEW,
    )


class ManualDeploymentSummaryStore(Protocol):
    """Keeps manual deployment summaries by code."""

    def find(self, code: str) -> ManualDeploymentSummary | None: ...

    def save(self, item: ManualDeploymentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeploymentSummary]: ...


@dataclass
class MemoryManualDeploymentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeploymentSummary]
    order: list[str]

    def find(self, code: str) -> ManualDeploymentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeploymentSummary) -> None:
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

    def list(self) -> list[ManualDeploymentSummary]:
        out: list[ManualDeploymentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_deployment_summary_store() -> ManualDeploymentSummaryStore:
    return MemoryManualDeploymentSummaryStore(items={}, order=[])


@dataclass
class CachedManualDeploymentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeploymentSummaryStore
    entries: dict[str, ManualDeploymentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeploymentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeploymentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeploymentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeploymentSummary]:
        return self.inner.list()


def new_cached_manual_deployment_summary_store(
    inner: MemoryManualDeploymentSummaryStore,
    ttl: int,
    clock: Clock,
) -> ManualDeploymentSummaryStore:
    return CachedManualDeploymentSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeploymentSummaryQuery:
    """Selects manual deployment summaries. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeploymentSummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeploymentSummary]) -> list[ManualDeploymentSummary]:
        matched: list[ManualDeploymentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_deployment_summaries(
    store: ManualDeploymentSummaryStore,
    query: ManualDeploymentSummaryQuery,
) -> list[ManualDeploymentSummary]:
    return query.apply(store.list())


@dataclass
class ManualDeploymentSummaryView:
    """How screens and exports show a manual deployment summary."""

    code: str
    label: str
    drift: str
    ends_at_text: str
    version_text: str
    starts_at_text: str
    watermark_text: str
    approved_text: str
    name: str
    title: str
    locale: str
    status_label: str


def to_manual_deployment_summary_view(item: ManualDeploymentSummary) -> ManualDeploymentSummaryView:
    return ManualDeploymentSummaryView(
        code=truncate(item.code, 120),
        label=item.label,
        drift=format(item.drift, ".2f"),
        ends_at_text=str(item.ends_at),
        version_text=str(item.version),
        starts_at_text=str(item.starts_at),
        watermark_text=str(item.watermark),
        approved_text=f"{item.approved}",
        name=item.name,
        title=item.title,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_manual_deployment_summary_views(items: list[ManualDeploymentSummary]) -> list[ManualDeploymentSummaryView]:
    views: list[ManualDeploymentSummaryView] = []
    for item in items:
        views.append(to_manual_deployment_summary_view(item))
    return views


def sum_manual_deployment_summary_view(view: ManualDeploymentSummaryView) -> float:
    parsed_drift = float(view.drift)
    parsed_ends_at = int(view.ends_at_text)
    parsed_version = int(view.version_text)
    return parsed_drift + float(parsed_ends_at) + float(parsed_version)


def manual_deployment_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_deployment_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70508.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70508.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_deployment_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
