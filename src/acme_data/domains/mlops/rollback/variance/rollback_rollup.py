"""Rollback rollups: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.adjustment.shadow_adjustment import ShadowAdjustment
from acme_data.domains.mlops.shadow.adjustment.strict_shadow_window import classify_strict_shadow_window
from acme_data.domains.mlops.training_run.proposal.training_run_proposal import classify_training_run_proposal
from acme_data.domains.mlops.training_run.proposal.training_run_template import TrainingRunTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackRollupStatus(StrEnum):
    """Where a rollback rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackRollup:
    """The record of a rollback rollup and its current status."""

    code: str
    title: str
    revision: int
    external_ref: str
    attempts: int
    created_at: int
    notes: str
    status: RollbackRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackRollupStatus) -> bool:
        match self.status:
            case RollbackRollupStatus.REQUESTED:
                match next_:
                    case RollbackRollupStatus.REVOKED:
                        return True
                return False
            case RollbackRollupStatus.GRANTED:
                return next_ == RollbackRollupStatus.REVOKED or next_ == RollbackRollupStatus.EXPIRED
            case RollbackRollupStatus.REVOKED:
                return next_ == RollbackRollupStatus.EXPIRED
        return False

    def move_to(self, next_: RollbackRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'rollback rollup'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.created_at) - float(self.revision), 2)

    def copy(self) -> RollbackRollup:
        return RollbackRollup(
            code=self.code,
            title=self.title,
            revision=self.revision,
            external_ref=self.external_ref,
            attempts=self.attempts,
            created_at=self.created_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_rollup(code: str, title: str) -> RollbackRollup:
    """Starts a rollback rollup in status requested."""
    return RollbackRollup(
        code=code,
        title=title,
        revision=0,
        external_ref="",
        attempts=0,
        created_at=0,
        notes="",
        status=RollbackRollupStatus.REQUESTED,
    )


class RollbackRollupStore(Protocol):
    """Keeps rollback rollups by code."""

    def find(self, code: str) -> RollbackRollup | None: ...

    def save(self, item: RollbackRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackRollup]: ...


@dataclass
class MemoryRollbackRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackRollup]
    order: list[str]

    def find(self, code: str) -> RollbackRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackRollup) -> None:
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

    def list(self) -> list[RollbackRollup]:
        out: list[RollbackRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_rollup_store() -> RollbackRollupStore:
    return MemoryRollbackRollupStore(items={}, order=[])


@dataclass
class CachedRollbackRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackRollupStore
    entries: dict[str, RollbackRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackRollup]:
        return self.inner.list()


def new_cached_rollback_rollup_store(
    inner: MemoryRollbackRollupStore,
    ttl: int,
    clock: Clock,
) -> RollbackRollupStore:
    return CachedRollbackRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackRollupQuery:
    """Selects rollback rollups. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackRollup]) -> list[RollbackRollup]:
        matched: list[RollbackRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_rollups(store: RollbackRollupStore, query: RollbackRollupQuery) -> list[RollbackRollup]:
    return query.apply(store.list())


class RollbackRollupFactor(Protocol):
    """One step of the rollback rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackRollup, value: float) -> float: ...


@dataclass
class MinimumRollbackRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollbackRollupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: RollbackRollup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CapRollbackRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleRollbackRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollbackRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollbackRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackRollupEngine:
    """Runs the rollback rollup steps in order and keeps a trace of each."""

    steps: list[RollbackRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollbackRollup) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rollback_rollup_engine(flags: Registry) -> RollbackRollupEngine:
    return RollbackRollupEngine(
        steps=[MinimumRollbackRollupAdjuster(minimum=9.1), RollbackRollupCreatedAtOffsetAdjuster(weight=0.99), CapRollbackRollupAdjuster(cap=36370.0), TitleRollbackRollupAdjuster(factors={"west": 1.22, "online": 1.27, "east": 0.93}), FlaggedRollbackRollupAdjuster(flags=flags, flag="rollback-rollup-default", percent=-6.8)],
        trace=[],
        floor=1.6,
        ceiling=35124.3,
    )


@dataclass
class RollbackRollupView:
    """How screens and exports show a rollback rollup."""

    code: str
    title: str
    revision_text: str
    external_ref: str
    attempts: str
    created_at_text: str
    notes: str
    status_label: str


def to_rollback_rollup_view(item: RollbackRollup) -> RollbackRollupView:
    return RollbackRollupView(
        code=item.code,
        title=item.title,
        revision_text=str(item.revision),
        external_ref=item.external_ref,
        attempts=str(item.attempts),
        created_at_text=str(item.created_at),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_rollup_views(items: list[RollbackRollup]) -> list[RollbackRollupView]:
    views: list[RollbackRollupView] = []
    for item in items:
        views.append(to_rollback_rollup_view(item))
    return views


def sum_rollback_rollup_view(view: RollbackRollupView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_attempts = int(view.attempts)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_revision) + float(parsed_attempts) + float(parsed_created_at)


@dataclass
class RollbackRollupReport:
    """Totals of rollback rollups by title."""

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


def build_rollback_rollup_report(title: str, items: list[RollbackRollup], clock: Clock) -> RollbackRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollbackRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 358.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 358.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rollback_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_rollback_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_shadow_adjustments_for_rollup(items: list[ShadowAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_rollback_rollups_from_adjustment(items: list[ShadowAdjustment]) -> list[RollbackRollup]:
    out: list[RollbackRollup] = []
    for item in items:
        derived = new_rollback_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_rollback_rollup(item: RollbackRollup) -> str:
    return classify_strict_shadow_window(item.effective_total())


def summarize_training_run_templates_for_rollup(items: list[TrainingRunTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_rollback_rollups_from_template(items: list[TrainingRunTemplate]) -> list[RollbackRollup]:
    out: list[RollbackRollup] = []
    for item in items:
        derived = new_rollback_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_rollback_rollup(item: RollbackRollup) -> str:
    return classify_training_run_proposal(item.effective_total())
