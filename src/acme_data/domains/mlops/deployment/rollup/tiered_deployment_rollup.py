"""Tiered deployment rollups: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.score.regional_rollback_score import (
    RegionalRollbackScore,
    regional_rollback_score_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredDeploymentRollupStatus(StrEnum):
    """Where a tiered deployment rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredDeploymentRollup:
    """The record of a tiered deployment rollup and its current status."""

    code: str
    title: str
    active: bool
    source: str
    row_count: int
    bytes_scanned: int
    status: TieredDeploymentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDeploymentRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredDeploymentRollupStatus) -> bool:
        match self.status:
            case TieredDeploymentRollupStatus.PLANNED:
                return next_ == TieredDeploymentRollupStatus.SCHEDULED or next_ == TieredDeploymentRollupStatus.COMPLETED
            case TieredDeploymentRollupStatus.SCHEDULED:
                return next_ == TieredDeploymentRollupStatus.COMPLETED
            case TieredDeploymentRollupStatus.IN_PROGRESS:
                match next_:
                    case TieredDeploymentRollupStatus.COMPLETED | TieredDeploymentRollupStatus.CANCELLED:
                        return True
                return False
            case TieredDeploymentRollupStatus.COMPLETED:
                match next_:
                    case TieredDeploymentRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDeploymentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered deployment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered deployment rollup'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) - float(self.bytes_scanned), 2)

    def copy(self) -> TieredDeploymentRollup:
        return TieredDeploymentRollup(
            code=self.code,
            title=self.title,
            active=self.active,
            source=self.source,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_deployment_rollup(code: str, title: str) -> TieredDeploymentRollup:
    """Starts a tiered deployment rollup in status planned."""
    return TieredDeploymentRollup(
        code=code,
        title=title,
        active=False,
        source="",
        row_count=0,
        bytes_scanned=0,
        status=TieredDeploymentRollupStatus.PLANNED,
    )


class TieredDeploymentRollupRule(Protocol):
    """A rule a tiered deployment rollup must pass. Check returns its problems, or none."""

    def check(self, item: TieredDeploymentRollup) -> list[str]: ...


@dataclass
class TieredDeploymentRollupAllowedSourceRule:
    allowed: list[str]

    def check(self, item: TieredDeploymentRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is stale"]
        return []


@dataclass
class TieredDeploymentRollupCodeLengthRule:
    max_length: int

    def check(self, item: TieredDeploymentRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDeploymentRollupTitleLengthRule:
    max_length: int

    def check(self, item: TieredDeploymentRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDeploymentRollupRequiredCodeRule:
    message: str

    def check(self, item: TieredDeploymentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDeploymentRollupBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredDeploymentRollup) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class TieredDeploymentRollupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TieredDeploymentRollup) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredDeploymentRollupValidator:
    """Runs every rule of a tiered deployment rollup."""

    rules: list[TieredDeploymentRollupRule]

    def validate(self, item: TieredDeploymentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDeploymentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDeploymentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_deployment_rollup_validator() -> TieredDeploymentRollupValidator:
    return TieredDeploymentRollupValidator(
        rules=[TieredDeploymentRollupAllowedSourceRule(allowed=["manual"]), TieredDeploymentRollupCodeLengthRule(max_length=64), TieredDeploymentRollupTitleLengthRule(max_length=32), TieredDeploymentRollupRequiredCodeRule(message="tiered deployment rollup needs this field"), TieredDeploymentRollupBytesScannedRangeRule(min=64, max=120), TieredDeploymentRollupRowCountRangeRule(min=1000, max=1000)],
    )


class TieredDeploymentRollupStore(Protocol):
    """Keeps tiered deployment rollups by code."""

    def find(self, code: str) -> TieredDeploymentRollup | None: ...

    def save(self, item: TieredDeploymentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDeploymentRollup]: ...


@dataclass
class MemoryTieredDeploymentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDeploymentRollup]
    order: list[str]

    def find(self, code: str) -> TieredDeploymentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDeploymentRollup) -> None:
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

    def list(self) -> list[TieredDeploymentRollup]:
        out: list[TieredDeploymentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_deployment_rollup_store() -> TieredDeploymentRollupStore:
    return MemoryTieredDeploymentRollupStore(items={}, order=[])


@dataclass
class CachedTieredDeploymentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDeploymentRollupStore
    entries: dict[str, TieredDeploymentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDeploymentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDeploymentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDeploymentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDeploymentRollup]:
        return self.inner.list()


def new_cached_tiered_deployment_rollup_store(
    inner: MemoryTieredDeploymentRollupStore,
    ttl: int,
    clock: Clock,
) -> TieredDeploymentRollupStore:
    return CachedTieredDeploymentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDeploymentRollupQuery:
    """Selects tiered deployment rollups. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDeploymentRollup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDeploymentRollup]) -> list[TieredDeploymentRollup]:
        matched: list[TieredDeploymentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_deployment_rollups(
    store: TieredDeploymentRollupStore,
    query: TieredDeploymentRollupQuery,
) -> list[TieredDeploymentRollup]:
    return query.apply(store.list())


def tiered_deployment_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77499.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77499.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_deployment_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_rollback_scores_for_rollup(items: list[RegionalRollbackScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_tiered_deployment_rollups_from_score(items: list[RegionalRollbackScore]) -> list[TieredDeploymentRollup]:
    out: list[TieredDeploymentRollup] = []
    for item in items:
        derived = new_tiered_deployment_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_tiered_deployment_rollup(item: TieredDeploymentRollup) -> float:
    return regional_rollback_score_weight(8, True)
