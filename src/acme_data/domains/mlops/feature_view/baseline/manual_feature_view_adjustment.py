"""Manual feature view adjustments: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.record_item.global_rollback_digest import (
    GlobalRollbackDigest,
    global_rollback_digest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualFeatureViewAdjustmentStatus(StrEnum):
    """Where a manual feature view adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualFeatureViewAdjustment:
    """A manual feature view adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    phone: str
    drift: float
    sample_rate: float
    description: str
    archived: bool
    status: ManualFeatureViewAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualFeatureViewAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualFeatureViewAdjustmentStatus) -> bool:
        match self.status:
            case ManualFeatureViewAdjustmentStatus.IDLE:
                return next_ == ManualFeatureViewAdjustmentStatus.WARMING
            case ManualFeatureViewAdjustmentStatus.WARMING:
                return next_ == ManualFeatureViewAdjustmentStatus.DRAINING or next_ == ManualFeatureViewAdjustmentStatus.STOPPED
            case ManualFeatureViewAdjustmentStatus.READY:
                match next_:
                    case ManualFeatureViewAdjustmentStatus.STOPPED:
                        return True
                return False
            case ManualFeatureViewAdjustmentStatus.DRAINING:
                match next_:
                    case ManualFeatureViewAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualFeatureViewAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual feature view adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'manual feature view adjustment'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.sample_rate + float(self.expires_at), 2)

    def copy(self) -> ManualFeatureViewAdjustment:
        return ManualFeatureViewAdjustment(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            phone=self.phone,
            drift=self.drift,
            sample_rate=self.sample_rate,
            description=self.description,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_feature_view_adjustment(code: str, title: str) -> ManualFeatureViewAdjustment:
    """Starts a manual feature view adjustment in status idle."""
    return ManualFeatureViewAdjustment(
        code=code,
        title=title,
        expires_at=0,
        phone="",
        drift=0.0,
        sample_rate=0.0,
        description="",
        archived=False,
        status=ManualFeatureViewAdjustmentStatus.IDLE,
    )


class ManualFeatureViewAdjustmentStore(Protocol):
    """Keeps manual feature view adjustments by code."""

    def find(self, code: str) -> ManualFeatureViewAdjustment | None: ...

    def save(self, item: ManualFeatureViewAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualFeatureViewAdjustment]: ...


@dataclass
class MemoryManualFeatureViewAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualFeatureViewAdjustment]
    order: list[str]

    def find(self, code: str) -> ManualFeatureViewAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualFeatureViewAdjustment) -> None:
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

    def list(self) -> list[ManualFeatureViewAdjustment]:
        out: list[ManualFeatureViewAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_feature_view_adjustment_store() -> ManualFeatureViewAdjustmentStore:
    return MemoryManualFeatureViewAdjustmentStore(items={}, order=[])


@dataclass
class CachedManualFeatureViewAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualFeatureViewAdjustmentStore
    entries: dict[str, ManualFeatureViewAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualFeatureViewAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualFeatureViewAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualFeatureViewAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualFeatureViewAdjustment]:
        return self.inner.list()


def new_cached_manual_feature_view_adjustment_store(
    inner: MemoryManualFeatureViewAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ManualFeatureViewAdjustmentStore:
    return CachedManualFeatureViewAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualFeatureViewAdjustmentQuery:
    """Selects manual feature view adjustments. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualFeatureViewAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualFeatureViewAdjustment]) -> list[ManualFeatureViewAdjustment]:
        matched: list[ManualFeatureViewAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_feature_view_adjustments(
    store: ManualFeatureViewAdjustmentStore,
    query: ManualFeatureViewAdjustmentQuery,
) -> list[ManualFeatureViewAdjustment]:
    return query.apply(store.list())


@dataclass
class ManualFeatureViewAdjustmentView:
    """How screens and exports show a manual feature view adjustment."""

    code: str
    title: str
    expires_at: str
    phone: str
    drift_text: str
    sample_rate: str
    description_text: str
    archived_text: str
    status_label: str


def to_manual_feature_view_adjustment_view(item: ManualFeatureViewAdjustment) -> ManualFeatureViewAdjustmentView:
    return ManualFeatureViewAdjustmentView(
        code=item.code,
        title=truncate(item.title, 64),
        expires_at=str(item.expires_at),
        phone=truncate(item.phone, 80),
        drift_text=format(item.drift, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        description_text=item.description,
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_feature_view_adjustment_views(
    items: list[ManualFeatureViewAdjustment],
) -> list[ManualFeatureViewAdjustmentView]:
    views: list[ManualFeatureViewAdjustmentView] = []
    for item in items:
        views.append(to_manual_feature_view_adjustment_view(item))
    return views


def sum_manual_feature_view_adjustment_view(view: ManualFeatureViewAdjustmentView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_drift = float(view.drift_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_expires_at) + parsed_drift + parsed_sample_rate


@dataclass
class ManualFeatureViewAdjustmentReport:
    """Totals of manual feature view adjustments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_feature_view_adjustment_report(
    title: str,
    items: list[ManualFeatureViewAdjustment],
    clock: Clock,
) -> ManualFeatureViewAdjustmentReport:
    groups: dict[str, list[ManualFeatureViewAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualFeatureViewAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ManualFeatureViewAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_feature_view_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_feature_view_adjustment_code(code: str) -> str:
    """Puts a manual feature view adjustment code in its canonical MFVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MFVA-"):
        return clean
    return f"MFVA-{clean.replace(' ', '-')}"


def probe_manual_feature_view_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-feature-view-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_rollback_digests_for_adjustment(items: list[GlobalRollbackDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_manual_feature_view_adjustments_from_digest(
    items: list[GlobalRollbackDigest],
) -> list[ManualFeatureViewAdjustment]:
    out: list[ManualFeatureViewAdjustment] = []
    for item in items:
        derived = new_manual_feature_view_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_manual_feature_view_adjustment(item: ManualFeatureViewAdjustment) -> str:
    return global_rollback_digest_bucket(item.adjusted_load())
