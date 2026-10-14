"""Connector proposals: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.metric.weighted_mapping_metric import classify_weighted_mapping_metric
from acme_data.domains.ingestion.mapping.metric.weighted_mapping_record import WeightedMappingRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorProposalStatus(StrEnum):
    """Where a connector proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorProposal:
    """One connector proposal, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    approved: bool
    watermark: int
    floor_value: float
    column: str
    batch_size: int
    cost: float
    status: ConnectorProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorProposalStatus) -> bool:
        match self.status:
            case ConnectorProposalStatus.DRAFT:
                return next_ == ConnectorProposalStatus.PENDING or next_ == ConnectorProposalStatus.SUSPENDED
            case ConnectorProposalStatus.PENDING:
                return next_ == ConnectorProposalStatus.SUSPENDED or next_ == ConnectorProposalStatus.CLOSED
            case ConnectorProposalStatus.ACTIVE:
                return next_ == ConnectorProposalStatus.SUSPENDED or next_ == ConnectorProposalStatus.CLOSED
            case ConnectorProposalStatus.SUSPENDED:
                return next_ == ConnectorProposalStatus.CLOSED
        return False

    def move_to(self, next_: ConnectorProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.floor_value - float(self.watermark), 2)

    def copy(self) -> ConnectorProposal:
        return ConnectorProposal(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            approved=self.approved,
            watermark=self.watermark,
            floor_value=self.floor_value,
            column=self.column,
            batch_size=self.batch_size,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_connector_proposal(code: str, label: str) -> ConnectorProposal:
    """Starts a connector proposal in status draft."""
    return ConnectorProposal(
        code=code,
        label=label,
        updated_at=0,
        approved=False,
        watermark=0,
        floor_value=0.0,
        column="",
        batch_size=0,
        cost=0.0,
        status=ConnectorProposalStatus.DRAFT,
    )


class ConnectorProposalStore(Protocol):
    """Keeps connector proposals by code."""

    def find(self, code: str) -> ConnectorProposal | None: ...

    def save(self, item: ConnectorProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorProposal]: ...


@dataclass
class MemoryConnectorProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorProposal]
    order: list[str]

    def find(self, code: str) -> ConnectorProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorProposal) -> None:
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

    def list(self) -> list[ConnectorProposal]:
        out: list[ConnectorProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_proposal_store() -> ConnectorProposalStore:
    return MemoryConnectorProposalStore(items={}, order=[])


@dataclass
class CachedConnectorProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorProposalStore
    entries: dict[str, ConnectorProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorProposal]:
        return self.inner.list()


def new_cached_connector_proposal_store(
    inner: MemoryConnectorProposalStore,
    ttl: int,
    clock: Clock,
) -> ConnectorProposalStore:
    return CachedConnectorProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorProposalQuery:
    """Selects connector proposals. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorProposal]) -> list[ConnectorProposal]:
        matched: list[ConnectorProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_proposals(
    store: ConnectorProposalStore,
    query: ConnectorProposalQuery,
) -> list[ConnectorProposal]:
    return query.apply(store.list())


class ConnectorProposalAdjuster(Protocol):
    """One step of the connector proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorProposal, value: float) -> float: ...


@dataclass
class RoundingConnectorProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapConnectorProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelConnectorProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConnectorProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConnectorProposalEngine:
    """Runs the connector proposal steps in order and keeps a trace of each."""

    steps: list[ConnectorProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorProposal) -> float:
        current = item.projected_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_proposal_engine() -> ConnectorProposalEngine:
    return ConnectorProposalEngine(
        steps=[RoundingConnectorProposalAdjuster(step=5.0), CapConnectorProposalAdjuster(cap=18771.0), LabelConnectorProposalAdjuster(factors={"west": 0.92})],
        trace=[],
        floor=4.3,
        ceiling=75613.8,
    )


@dataclass
class ConnectorProposalReport:
    """Totals of connector proposals by label."""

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


def build_connector_proposal_report(
    title: str,
    items: list[ConnectorProposal],
    clock: Clock,
) -> ConnectorProposalReport:
    groups: dict[str, list[ConnectorProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ConnectorProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_connector_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_connector_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_mapping_records_for_proposal(items: list[WeightedMappingRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_connector_proposals_from_record(items: list[WeightedMappingRecord]) -> list[ConnectorProposal]:
    out: list[ConnectorProposal] = []
    for item in items:
        derived = new_connector_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_connector_proposal(item: ConnectorProposal) -> str:
    return classify_weighted_mapping_metric(item.projected_total())
