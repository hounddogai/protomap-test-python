"""Experiment proposals: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentProposalStatus(StrEnum):
    """Where a experiment proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentProposal:
    """The record of a experiment proposal and its current status."""

    code: str
    name: str
    unit: str
    archived: bool
    ceiling: float
    feature_name: str
    ends_at: int
    starts_at: int
    active: bool
    sequence: int
    column: str
    status: ExperimentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentProposalStatus) -> bool:
        match self.status:
            case ExperimentProposalStatus.NEW:
                match next_:
                    case ExperimentProposalStatus.QUEUED | ExperimentProposalStatus.RUNNING:
                        return True
                return False
            case ExperimentProposalStatus.QUEUED:
                return next_ == ExperimentProposalStatus.RUNNING or next_ == ExperimentProposalStatus.FAILED
            case ExperimentProposalStatus.RUNNING:
                match next_:
                    case ExperimentProposalStatus.DONE | ExperimentProposalStatus.FAILED:
                        return True
                return False
            case ExperimentProposalStatus.DONE:
                return next_ == ExperimentProposalStatus.FAILED
        return False

    def move_to(self, next_: ExperimentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(self.ceiling + float(self.starts_at), 2)

    def copy(self) -> ExperimentProposal:
        return ExperimentProposal(
            code=self.code,
            name=self.name,
            unit=self.unit,
            archived=self.archived,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            active=self.active,
            sequence=self.sequence,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_experiment_proposal(code: str, name: str) -> ExperimentProposal:
    """Starts a experiment proposal in status new."""
    return ExperimentProposal(
        code=code,
        name=name,
        unit="",
        archived=False,
        ceiling=0.0,
        feature_name="",
        ends_at=0,
        starts_at=0,
        active=False,
        sequence=0,
        column="",
        status=ExperimentProposalStatus.NEW,
    )


class ExperimentProposalStore(Protocol):
    """Keeps experiment proposals by code."""

    def find(self, code: str) -> ExperimentProposal | None: ...

    def save(self, item: ExperimentProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentProposal]: ...


@dataclass
class MemoryExperimentProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentProposal]
    order: list[str]

    def find(self, code: str) -> ExperimentProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentProposal) -> None:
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

    def list(self) -> list[ExperimentProposal]:
        out: list[ExperimentProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_proposal_store() -> ExperimentProposalStore:
    return MemoryExperimentProposalStore(items={}, order=[])


@dataclass
class CachedExperimentProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentProposalStore
    entries: dict[str, ExperimentProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentProposal]:
        return self.inner.list()


def new_cached_experiment_proposal_store(
    inner: MemoryExperimentProposalStore,
    ttl: int,
    clock: Clock,
) -> ExperimentProposalStore:
    return CachedExperimentProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentProposalQuery:
    """Selects experiment proposals. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentProposal) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentProposal]) -> list[ExperimentProposal]:
        matched: list[ExperimentProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_proposals(
    store: ExperimentProposalStore,
    query: ExperimentProposalQuery,
) -> list[ExperimentProposal]:
    return query.apply(store.list())


class ExperimentProposalAdjuster(Protocol):
    """One step of the experiment proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentProposal, value: float) -> float: ...


@dataclass
class MinimumExperimentProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExperimentProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExperimentProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExperimentProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExperimentProposalEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ExperimentProposal, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class ExperimentProposalEngine:
    """Runs the experiment proposal steps in order and keeps a trace of each."""

    steps: list[ExperimentProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentProposal) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_proposal_engine() -> ExperimentProposalEngine:
    return ExperimentProposalEngine(
        steps=[MinimumExperimentProposalAdjuster(minimum=6.1), CapExperimentProposalAdjuster(cap=29411.0), TieredExperimentProposalAdjuster(bounds=[2578.0, 8393.0], rates=[0.94, 1.2]), RoundingExperimentProposalAdjuster(step=0.1), ExperimentProposalEndsAtOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=0.2,
        ceiling=77063.6,
    )


@dataclass
class ExperimentProposalView:
    """How screens and exports show a experiment proposal."""

    code_text: str
    name: str
    unit: str
    archived_text: str
    ceiling: str
    feature_name: str
    ends_at: str
    starts_at: str
    active: str
    sequence: str
    column_text: str
    status_label: str


def to_experiment_proposal_view(item: ExperimentProposal) -> ExperimentProposalView:
    return ExperimentProposalView(
        code_text=truncate(item.code, 64),
        name=item.name,
        unit=item.unit,
        archived_text=f"{item.archived}",
        ceiling=format(item.ceiling, ".2f"),
        feature_name=truncate(item.feature_name, 120),
        ends_at=str(item.ends_at),
        starts_at=str(item.starts_at),
        active=f"{item.active}",
        sequence=str(item.sequence),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_experiment_proposal_views(items: list[ExperimentProposal]) -> list[ExperimentProposalView]:
    views: list[ExperimentProposalView] = []
    for item in items:
        views.append(to_experiment_proposal_view(item))
    return views


def sum_experiment_proposal_view(view: ExperimentProposalView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at)
    return parsed_ceiling + float(parsed_ends_at) + float(parsed_starts_at)


@dataclass
class ExperimentProposalReport:
    """Totals of experiment proposals by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_experiment_proposal_report(
    title: str,
    items: list[ExperimentProposal],
    clock: Clock,
) -> ExperimentProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def experiment_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_experiment_proposal_code(code: str) -> str:
    """Puts a experiment proposal code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"
