"""Pending deployment variances: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingDeploymentVarianceStatus(StrEnum):
    """Where a pending deployment variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingDeploymentVariance:
    """A pending deployment variance as the deployment team keeps it."""

    code: str
    label: str
    external_ref: str
    sample_rate: float
    tags: list[str]
    watermark: int
    accuracy: float
    status: PendingDeploymentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeploymentVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingDeploymentVarianceStatus) -> bool:
        match self.status:
            case PendingDeploymentVarianceStatus.IDLE:
                return next_ == PendingDeploymentVarianceStatus.WARMING or next_ == PendingDeploymentVarianceStatus.DRAINING
            case PendingDeploymentVarianceStatus.WARMING:
                return next_ == PendingDeploymentVarianceStatus.READY or next_ == PendingDeploymentVarianceStatus.STOPPED
            case PendingDeploymentVarianceStatus.READY:
                return next_ == PendingDeploymentVarianceStatus.DRAINING
            case PendingDeploymentVarianceStatus.DRAINING:
                match next_:
                    case PendingDeploymentVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDeploymentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending deployment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.watermark) - self.sample_rate, 2)

    def copy(self) -> PendingDeploymentVariance:
        return PendingDeploymentVariance(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            tags=self.tags,
            watermark=self.watermark,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_deployment_variance(code: str, label: str) -> PendingDeploymentVariance:
    """Starts a pending deployment variance in status idle."""
    return PendingDeploymentVariance(
        code=code,
        label=label,
        external_ref="",
        sample_rate=0.0,
        tags=[],
        watermark=0,
        accuracy=0.0,
        status=PendingDeploymentVarianceStatus.IDLE,
    )


class PendingDeploymentVarianceStore(Protocol):
    """Keeps pending deployment variances by code."""

    def find(self, code: str) -> PendingDeploymentVariance | None: ...

    def save(self, item: PendingDeploymentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeploymentVariance]: ...


@dataclass
class MemoryPendingDeploymentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeploymentVariance]
    order: list[str]

    def find(self, code: str) -> PendingDeploymentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeploymentVariance) -> None:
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

    def list(self) -> list[PendingDeploymentVariance]:
        out: list[PendingDeploymentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_deployment_variance_store() -> PendingDeploymentVarianceStore:
    return MemoryPendingDeploymentVarianceStore(items={}, order=[])


@dataclass
class CachedPendingDeploymentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeploymentVarianceStore
    entries: dict[str, PendingDeploymentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeploymentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeploymentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeploymentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeploymentVariance]:
        return self.inner.list()


def new_cached_pending_deployment_variance_store(
    inner: MemoryPendingDeploymentVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingDeploymentVarianceStore:
    return CachedPendingDeploymentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeploymentVarianceQuery:
    """Selects pending deployment variances. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeploymentVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeploymentVariance]) -> list[PendingDeploymentVariance]:
        matched: list[PendingDeploymentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_deployment_variances(
    store: PendingDeploymentVarianceStore,
    query: PendingDeploymentVarianceQuery,
) -> list[PendingDeploymentVariance]:
    return query.apply(store.list())


@dataclass
class PendingDeploymentVarianceView:
    """How screens and exports show a pending deployment variance."""

    code: str
    label: str
    external_ref: str
    sample_rate: str
    watermark: str
    accuracy: str
    status_label: str


def to_pending_deployment_variance_view(item: PendingDeploymentVariance) -> PendingDeploymentVarianceView:
    return PendingDeploymentVarianceView(
        code=truncate(item.code, 80),
        label=item.label,
        external_ref=truncate(item.external_ref, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        watermark=str(item.watermark),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_deployment_variance_views(
    items: list[PendingDeploymentVariance],
) -> list[PendingDeploymentVarianceView]:
    views: list[PendingDeploymentVarianceView] = []
    for item in items:
        views.append(to_pending_deployment_variance_view(item))
    return views


def sum_pending_deployment_variance_view(view: PendingDeploymentVarianceView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_watermark = int(view.watermark)
    parsed_accuracy = float(view.accuracy)
    return parsed_sample_rate + float(parsed_watermark) + parsed_accuracy


def pending_deployment_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_pending_deployment_variance_code(code: str) -> str:
    """Puts a pending deployment variance code in its canonical PDV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDV-"):
        return clean
    return f"PDV-{clean.replace(' ', '-')}"


def merge_pending_deployment_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
