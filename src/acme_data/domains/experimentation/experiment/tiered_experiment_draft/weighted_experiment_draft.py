"""Weighted experiment drafts: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.segment.rolling_exposure_rollup import RollingExposureRollup
from acme_data.domains.experimentation.exposure.segment.seasonal_exposure_forecast import (
    classify_seasonal_exposure_forecast,
)
from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.global_guardrail_reservation import (
    GlobalGuardrailReservation,
)
from acme_data.domains.experimentation.guardrail.guardrail_checkpoint.primary_guardrail_assignment import (
    primary_guardrail_assignment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedExperimentDraftStatus(StrEnum):
    """Where a weighted experiment draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedExperimentDraft:
    """One weighted experiment draft, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    row_count: int
    pinned: bool
    starts_at: int
    model_id: str
    name: str
    status: WeightedExperimentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExperimentDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedExperimentDraftStatus) -> bool:
        match self.status:
            case WeightedExperimentDraftStatus.PROPOSED:
                return next_ == WeightedExperimentDraftStatus.WITHDRAWN
            case WeightedExperimentDraftStatus.APPROVED:
                match next_:
                    case WeightedExperimentDraftStatus.REJECTED:
                        return True
                return False
            case WeightedExperimentDraftStatus.REJECTED:
                match next_:
                    case WeightedExperimentDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExperimentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted experiment draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(float(self.row_count) * float(self.starts_at), 2)

    def copy(self) -> WeightedExperimentDraft:
        return WeightedExperimentDraft(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            row_count=self.row_count,
            pinned=self.pinned,
            starts_at=self.starts_at,
            model_id=self.model_id,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_experiment_draft(code: str, label: str) -> WeightedExperimentDraft:
    """Starts a weighted experiment draft in status proposed."""
    return WeightedExperimentDraft(
        code=code,
        label=label,
        external_ref="",
        row_count=0,
        pinned=False,
        starts_at=0,
        model_id="",
        name="",
        status=WeightedExperimentDraftStatus.PROPOSED,
    )


class WeightedExperimentDraftStore(Protocol):
    """Keeps weighted experiment drafts by code."""

    def find(self, code: str) -> WeightedExperimentDraft | None: ...

    def save(self, item: WeightedExperimentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExperimentDraft]: ...


@dataclass
class MemoryWeightedExperimentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExperimentDraft]
    order: list[str]

    def find(self, code: str) -> WeightedExperimentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExperimentDraft) -> None:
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

    def list(self) -> list[WeightedExperimentDraft]:
        out: list[WeightedExperimentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_experiment_draft_store() -> WeightedExperimentDraftStore:
    return MemoryWeightedExperimentDraftStore(items={}, order=[])


@dataclass
class CachedWeightedExperimentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExperimentDraftStore
    entries: dict[str, WeightedExperimentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExperimentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExperimentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExperimentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExperimentDraft]:
        return self.inner.list()


def new_cached_weighted_experiment_draft_store(
    inner: MemoryWeightedExperimentDraftStore,
    ttl: int,
    clock: Clock,
) -> WeightedExperimentDraftStore:
    return CachedWeightedExperimentDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExperimentDraftQuery:
    """Selects weighted experiment drafts. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExperimentDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExperimentDraft]) -> list[WeightedExperimentDraft]:
        matched: list[WeightedExperimentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_experiment_drafts(
    store: WeightedExperimentDraftStore,
    query: WeightedExperimentDraftQuery,
) -> list[WeightedExperimentDraft]:
    return query.apply(store.list())


class WeightedExperimentDraftFactor(Protocol):
    """One step of the weighted experiment draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExperimentDraft, value: float) -> float: ...


@dataclass
class CapWeightedExperimentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExperimentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedExperimentDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExperimentDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedExperimentDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExperimentDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExperimentDraftRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: WeightedExperimentDraft, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class WeightedExperimentDraftEngine:
    """Runs the weighted experiment draft steps in order and keeps a trace of each."""

    steps: list[WeightedExperimentDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedExperimentDraft) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExperimentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_experiment_draft_engine(flags: Registry) -> WeightedExperimentDraftEngine:
    return WeightedExperimentDraftEngine(
        steps=[CapWeightedExperimentDraftAdjuster(cap=19565.0), MinimumWeightedExperimentDraftAdjuster(minimum=19.2), FlaggedWeightedExperimentDraftAdjuster(flags=flags, flag="weighted-experiment-draft-strict", percent=-2.2), WeightedExperimentDraftRowCountOffsetAdjuster(weight=1.25)],
        trace=[],
        floor=1.5,
        ceiling=87249.5,
    )


@dataclass
class WeightedExperimentDraftReport:
    """Totals of weighted experiment drafts by label."""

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


def build_weighted_experiment_draft_report(
    title: str,
    items: list[WeightedExperimentDraft],
    clock: Clock,
) -> WeightedExperimentDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExperimentDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_experiment_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_experiment_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_guardrail_reservations_for_draft(items: list[GlobalGuardrailReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_weighted_experiment_drafts_from_reservation(
    items: list[GlobalGuardrailReservation],
) -> list[WeightedExperimentDraft]:
    out: list[WeightedExperimentDraft] = []
    for item in items:
        derived = new_weighted_experiment_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_weighted_experiment_draft(item: WeightedExperimentDraft) -> float:
    return primary_guardrail_assignment_weight(2, True)


def summarize_rolling_exposure_rollups_for_draft(items: list[RollingExposureRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_weighted_experiment_drafts_from_rollup(
    items: list[RollingExposureRollup],
) -> list[WeightedExperimentDraft]:
    out: list[WeightedExperimentDraft] = []
    for item in items:
        derived = new_weighted_experiment_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_weighted_experiment_draft(item: WeightedExperimentDraft) -> str:
    return classify_seasonal_exposure_forecast(item.effective_load())
