"""Primary rollback thresholds: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.budget.primary_deployment_budget import PrimaryDeploymentBudget
from acme_data.domains.mlops.deployment.budget.tiered_deployment_summary import tiered_deployment_summary_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryRollbackThresholdStatus(StrEnum):
    """Where a primary rollback threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryRollbackThreshold:
    """One primary rollback threshold, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    country: str
    partition: str
    title: str
    external_ref: str
    job_id: str
    score: float
    status: PrimaryRollbackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRollbackThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRollbackThresholdStatus) -> bool:
        match self.status:
            case PrimaryRollbackThresholdStatus.PLANNED:
                return next_ == PrimaryRollbackThresholdStatus.IN_PROGRESS or next_ == PrimaryRollbackThresholdStatus.COMPLETED
            case PrimaryRollbackThresholdStatus.SCHEDULED:
                match next_:
                    case PrimaryRollbackThresholdStatus.CANCELLED:
                        return True
                return False
            case PrimaryRollbackThresholdStatus.IN_PROGRESS:
                match next_:
                    case PrimaryRollbackThresholdStatus.COMPLETED:
                        return True
                return False
            case PrimaryRollbackThresholdStatus.COMPLETED:
                return next_ == PrimaryRollbackThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryRollbackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rollback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryRollbackThreshold:
        return PrimaryRollbackThreshold(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            country=self.country,
            partition=self.partition,
            title=self.title,
            external_ref=self.external_ref,
            job_id=self.job_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_rollback_threshold(code: str, label: str) -> PrimaryRollbackThreshold:
    """Starts a primary rollback threshold in status planned."""
    return PrimaryRollbackThreshold(
        code=code,
        label=label,
        model_id="",
        country="",
        partition="",
        title="",
        external_ref="",
        job_id="",
        score=0.0,
        status=PrimaryRollbackThresholdStatus.PLANNED,
    )


class PrimaryRollbackThresholdStore(Protocol):
    """Keeps primary rollback thresholds by code."""

    def find(self, code: str) -> PrimaryRollbackThreshold | None: ...

    def save(self, item: PrimaryRollbackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRollbackThreshold]: ...


@dataclass
class MemoryPrimaryRollbackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRollbackThreshold]
    order: list[str]

    def find(self, code: str) -> PrimaryRollbackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRollbackThreshold) -> None:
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

    def list(self) -> list[PrimaryRollbackThreshold]:
        out: list[PrimaryRollbackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rollback_threshold_store() -> PrimaryRollbackThresholdStore:
    return MemoryPrimaryRollbackThresholdStore(items={}, order=[])


@dataclass
class CachedPrimaryRollbackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRollbackThresholdStore
    entries: dict[str, PrimaryRollbackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRollbackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRollbackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRollbackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRollbackThreshold]:
        return self.inner.list()


def new_cached_primary_rollback_threshold_store(
    inner: MemoryPrimaryRollbackThresholdStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRollbackThresholdStore:
    return CachedPrimaryRollbackThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRollbackThresholdQuery:
    """Selects primary rollback thresholds. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRollbackThreshold) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRollbackThreshold]) -> list[PrimaryRollbackThreshold]:
        matched: list[PrimaryRollbackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rollback_thresholds(
    store: PrimaryRollbackThresholdStore,
    query: PrimaryRollbackThresholdQuery,
) -> list[PrimaryRollbackThreshold]:
    return query.apply(store.list())


@dataclass
class PrimaryRollbackThresholdView:
    """How screens and exports show a primary rollback threshold."""

    code: str
    label: str
    model_id: str
    country: str
    partition_text: str
    title: str
    external_ref: str
    job_id_text: str
    score_text: str
    status_label: str


def to_primary_rollback_threshold_view(item: PrimaryRollbackThreshold) -> PrimaryRollbackThresholdView:
    return PrimaryRollbackThresholdView(
        code=truncate(item.code, 120),
        label=item.label,
        model_id=truncate(item.model_id, 80),
        country=item.country,
        partition_text=item.partition,
        title=item.title,
        external_ref=truncate(item.external_ref, 120),
        job_id_text=item.job_id,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rollback_threshold_views(
    items: list[PrimaryRollbackThreshold],
) -> list[PrimaryRollbackThresholdView]:
    views: list[PrimaryRollbackThresholdView] = []
    for item in items:
        views.append(to_primary_rollback_threshold_view(item))
    return views


def sum_primary_rollback_threshold_view(view: PrimaryRollbackThresholdView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


def probe_primary_rollback_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-rollback-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_rollback_threshold_code(code: str) -> str:
    """Puts a primary rollback threshold code in its canonical PRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRT-"):
        return clean
    return f"PRT-{clean.replace(' ', '-')}"


def merge_primary_rollback_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_deployment_budgets_for_threshold(items: list[PrimaryDeploymentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_primary_rollback_thresholds_from_budget(
    items: list[PrimaryDeploymentBudget],
) -> list[PrimaryRollbackThreshold]:
    out: list[PrimaryRollbackThreshold] = []
    for item in items:
        derived = new_primary_rollback_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_primary_rollback_threshold(item: PrimaryRollbackThreshold) -> float:
    return tiered_deployment_summary_weight(6, True)
