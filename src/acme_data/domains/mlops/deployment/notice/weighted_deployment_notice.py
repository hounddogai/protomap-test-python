"""Weighted deployment notices: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.allocation.evaluation_allocation import evaluation_allocation_weight
from acme_data.domains.mlops.evaluation.allocation.scheduled_evaluation_mapping import ScheduledEvaluationMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class WeightedDeploymentNoticeStatus(StrEnum):
    """Where a weighted deployment notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedDeploymentNotice:
    """A weighted deployment notice. Its code is unique within a tenant."""

    code: str
    name: str
    summary: str
    owner_team: str
    attempts: int
    locale: str
    job_id: str
    column: str
    region: str
    batch_size: int
    status: WeightedDeploymentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentNoticeStatus) -> bool:
        match self.status:
            case WeightedDeploymentNoticeStatus.NEW:
                return next_ == WeightedDeploymentNoticeStatus.QUEUED or next_ == WeightedDeploymentNoticeStatus.RUNNING
            case WeightedDeploymentNoticeStatus.QUEUED:
                match next_:
                    case WeightedDeploymentNoticeStatus.RUNNING | WeightedDeploymentNoticeStatus.DONE:
                        return True
                return False
            case WeightedDeploymentNoticeStatus.RUNNING:
                return next_ == WeightedDeploymentNoticeStatus.DONE or next_ == WeightedDeploymentNoticeStatus.FAILED
            case WeightedDeploymentNoticeStatus.DONE:
                match next_:
                    case WeightedDeploymentNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeploymentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.attempts) - float(self.batch_size), 2)

    def copy(self) -> WeightedDeploymentNotice:
        return WeightedDeploymentNotice(
            code=self.code,
            name=self.name,
            summary=self.summary,
            owner_team=self.owner_team,
            attempts=self.attempts,
            locale=self.locale,
            job_id=self.job_id,
            column=self.column,
            region=self.region,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_deployment_notice(code: str, name: str) -> WeightedDeploymentNotice:
    """Starts a weighted deployment notice in status new."""
    return WeightedDeploymentNotice(
        code=code,
        name=name,
        summary="",
        owner_team="",
        attempts=0,
        locale="",
        job_id="",
        column="",
        region="",
        batch_size=0,
        status=WeightedDeploymentNoticeStatus.NEW,
    )


class WeightedDeploymentNoticeStore(Protocol):
    """Keeps weighted deployment notices by code."""

    def find(self, code: str) -> WeightedDeploymentNotice | None: ...

    def save(self, item: WeightedDeploymentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeploymentNotice]: ...


@dataclass
class MemoryWeightedDeploymentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeploymentNotice]
    order: list[str]

    def find(self, code: str) -> WeightedDeploymentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeploymentNotice) -> None:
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

    def list(self) -> list[WeightedDeploymentNotice]:
        out: list[WeightedDeploymentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_deployment_notice_store() -> WeightedDeploymentNoticeStore:
    return MemoryWeightedDeploymentNoticeStore(items={}, order=[])


@dataclass
class CachedWeightedDeploymentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeploymentNoticeStore
    entries: dict[str, WeightedDeploymentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeploymentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeploymentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeploymentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeploymentNotice]:
        return self.inner.list()


def new_cached_weighted_deployment_notice_store(
    inner: MemoryWeightedDeploymentNoticeStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeploymentNoticeStore:
    return CachedWeightedDeploymentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeploymentNoticeQuery:
    """Selects weighted deployment notices. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeploymentNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeploymentNotice]) -> list[WeightedDeploymentNotice]:
        matched: list[WeightedDeploymentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_deployment_notices(
    store: WeightedDeploymentNoticeStore,
    query: WeightedDeploymentNoticeQuery,
) -> list[WeightedDeploymentNotice]:
    return query.apply(store.list())


@dataclass
class WeightedDeploymentNoticeView:
    """How screens and exports show a weighted deployment notice."""

    code: str
    name: str
    summary_text: str
    owner_team: str
    attempts: str
    locale_text: str
    job_id_text: str
    column: str
    region: str
    batch_size: str
    status_label: str


def to_weighted_deployment_notice_view(item: WeightedDeploymentNotice) -> WeightedDeploymentNoticeView:
    return WeightedDeploymentNoticeView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        summary_text=item.summary,
        owner_team=item.owner_team,
        attempts=str(item.attempts),
        locale_text=item.locale,
        job_id_text=item.job_id,
        column=item.column,
        region=truncate(item.region, 40),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_deployment_notice_views(
    items: list[WeightedDeploymentNotice],
) -> list[WeightedDeploymentNoticeView]:
    views: list[WeightedDeploymentNoticeView] = []
    for item in items:
        views.append(to_weighted_deployment_notice_view(item))
    return views


def sum_weighted_deployment_notice_view(view: WeightedDeploymentNoticeView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_attempts) + float(parsed_batch_size)


def classify_weighted_deployment_notice(score: float) -> str:
    """Names the band a weighted deployment notice score falls in."""
    if score < 20.6:
        return "elevated"
    if score < 66.5:
        return "watch"
    if score < 70.9:
        return "ok"
    if score < 72.0:
        return "minimal"
    return "medium"


def weighted_deployment_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_deployment_notice_code(code: str) -> str:
    """Puts a weighted deployment notice code in its canonical WDN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDN-"):
        return clean
    return f"WDN-{clean.replace(' ', '-')}"


def summarize_scheduled_evaluation_mappings_for_notice(items: list[ScheduledEvaluationMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_weighted_deployment_notices_from_mapping(
    items: list[ScheduledEvaluationMapping],
) -> list[WeightedDeploymentNotice]:
    out: list[WeightedDeploymentNotice] = []
    for item in items:
        derived = new_weighted_deployment_notice(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_weighted_deployment_notice(item: WeightedDeploymentNotice) -> float:
    return evaluation_allocation_weight(5, True)
