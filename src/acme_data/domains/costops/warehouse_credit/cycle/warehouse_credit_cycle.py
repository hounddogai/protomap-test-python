"""Warehouse credit cycles: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.fallback_cluster_window.idle_cluster_checkpoint import (
    IdleClusterCheckpoint,
    idle_cluster_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditCycleStatus(StrEnum):
    """Where a warehouse credit cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WarehouseCreditCycle:
    """One warehouse credit cycle, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    visible: bool
    updated_at: int
    summary: str
    dataset_id: str
    external_ref: str
    title: str
    freshness_hours: int
    status: WarehouseCreditCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditCycleStatus) -> bool:
        match self.status:
            case WarehouseCreditCycleStatus.NEW:
                match next_:
                    case WarehouseCreditCycleStatus.QUEUED | WarehouseCreditCycleStatus.DONE:
                        return True
                return False
            case WarehouseCreditCycleStatus.QUEUED:
                match next_:
                    case WarehouseCreditCycleStatus.RUNNING | WarehouseCreditCycleStatus.DONE:
                        return True
                return False
            case WarehouseCreditCycleStatus.RUNNING:
                match next_:
                    case WarehouseCreditCycleStatus.DONE | WarehouseCreditCycleStatus.FAILED:
                        return True
                return False
            case WarehouseCreditCycleStatus.DONE:
                return next_ == WarehouseCreditCycleStatus.FAILED
        return False

    def move_to(self, next_: WarehouseCreditCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) + float(self.updated_at), 2)

    def copy(self) -> WarehouseCreditCycle:
        return WarehouseCreditCycle(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            visible=self.visible,
            updated_at=self.updated_at,
            summary=self.summary,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            title=self.title,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_cycle(code: str, label: str) -> WarehouseCreditCycle:
    """Starts a warehouse credit cycle in status new."""
    return WarehouseCreditCycle(
        code=code,
        label=label,
        schema_version=0,
        visible=False,
        updated_at=0,
        summary="",
        dataset_id="",
        external_ref="",
        title="",
        freshness_hours=0,
        status=WarehouseCreditCycleStatus.NEW,
    )


class WarehouseCreditCycleRule(Protocol):
    """A rule a warehouse credit cycle must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditCycle) -> list[str]: ...


@dataclass
class WarehouseCreditCycleSummaryLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditCycle) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditCycleRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditCycleDatasetIdLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditCycle) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditCycleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditCycle) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditCycleAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is unknown"]
        return []


@dataclass
class WarehouseCreditCycleValidator:
    """Runs every rule of a warehouse credit cycle."""

    rules: list[WarehouseCreditCycleRule]

    def validate(self, item: WarehouseCreditCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_cycle_validator() -> WarehouseCreditCycleValidator:
    return WarehouseCreditCycleValidator(
        rules=[WarehouseCreditCycleSummaryLengthRule(max_length=64), WarehouseCreditCycleRequiredLabelRule(message="warehouse credit cycle needs a value"), WarehouseCreditCycleDatasetIdLengthRule(max_length=16), WarehouseCreditCycleUpdatedAtRangeRule(min=1000, max=3600), WarehouseCreditCycleAllowedSummaryRule(allowed=["rolling", "pending"])],
    )


class WarehouseCreditCycleStore(Protocol):
    """Keeps warehouse credit cycles by code."""

    def find(self, code: str) -> WarehouseCreditCycle | None: ...

    def save(self, item: WarehouseCreditCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditCycle]: ...


@dataclass
class MemoryWarehouseCreditCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditCycle]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditCycle) -> None:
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

    def list(self) -> list[WarehouseCreditCycle]:
        out: list[WarehouseCreditCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_cycle_store() -> WarehouseCreditCycleStore:
    return MemoryWarehouseCreditCycleStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditCycleStore
    entries: dict[str, WarehouseCreditCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditCycle]:
        return self.inner.list()


def new_cached_warehouse_credit_cycle_store(
    inner: MemoryWarehouseCreditCycleStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditCycleStore:
    return CachedWarehouseCreditCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditCycleQuery:
    """Selects warehouse credit cycles. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditCycle]) -> list[WarehouseCreditCycle]:
        matched: list[WarehouseCreditCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_cycles(
    store: WarehouseCreditCycleStore,
    query: WarehouseCreditCycleQuery,
) -> list[WarehouseCreditCycle]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditCycleView:
    """How screens and exports show a warehouse credit cycle."""

    code: str
    label_text: str
    schema_version: str
    visible: str
    updated_at: str
    summary: str
    dataset_id: str
    external_ref: str
    title: str
    freshness_hours: str
    status_label: str


def to_warehouse_credit_cycle_view(item: WarehouseCreditCycle) -> WarehouseCreditCycleView:
    return WarehouseCreditCycleView(
        code=truncate(item.code, 120),
        label_text=truncate(item.label, 120),
        schema_version=str(item.schema_version),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        summary=item.summary,
        dataset_id=item.dataset_id,
        external_ref=truncate(item.external_ref, 80),
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_cycle_views(items: list[WarehouseCreditCycle]) -> list[WarehouseCreditCycleView]:
    views: list[WarehouseCreditCycleView] = []
    for item in items:
        views.append(to_warehouse_credit_cycle_view(item))
    return views


def sum_warehouse_credit_cycle_view(view: WarehouseCreditCycleView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_updated_at = int(view.updated_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_schema_version) + float(parsed_updated_at) + float(parsed_freshness_hours)


@dataclass
class WarehouseCreditCycleReport:
    """Totals of warehouse credit cycles by label."""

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


def build_warehouse_credit_cycle_report(
    title: str,
    items: list[WarehouseCreditCycle],
    clock: Clock,
) -> WarehouseCreditCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditCycleCoordinator:
    """Moves warehouse credit cycles through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditCycleStore
    validator: WarehouseCreditCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditCycleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditCycleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_warehouse_credit_cycle_coordinator(
    store: WarehouseCreditCycleStore,
    clock: Clock,
) -> WarehouseCreditCycleCoordinator:
    return WarehouseCreditCycleCoordinator(
        store=store,
        validator=default_warehouse_credit_cycle_validator(),
        clock=clock,
        journal=[],
    )


def probe_warehouse_credit_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def warehouse_credit_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_idle_cluster_checkpoints_for_cycle(items: list[IdleClusterCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_warehouse_credit_cycles_from_checkpoint(
    items: list[IdleClusterCheckpoint],
) -> list[WarehouseCreditCycle]:
    out: list[WarehouseCreditCycle] = []
    for item in items:
        derived = new_warehouse_credit_cycle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_warehouse_credit_cycle(item: WarehouseCreditCycle) -> str:
    return idle_cluster_checkpoint_bucket(item.weighted_exposure())
