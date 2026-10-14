"""Batched evaluation proposals: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedEvaluationProposalStatus(StrEnum):
    """Where a batched evaluation proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedEvaluationProposal:
    """A batched evaluation proposal. Its code is unique within a tenant."""

    code: str
    label: str
    accuracy: float
    batch_size: int
    model_id: str
    window_days: int
    updated_at: int
    dataset_id: str
    grace_days: int
    summary: str
    archived: bool
    status: BatchedEvaluationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedEvaluationProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedEvaluationProposalStatus) -> bool:
        match self.status:
            case BatchedEvaluationProposalStatus.PROPOSED:
                match next_:
                    case BatchedEvaluationProposalStatus.REJECTED:
                        return True
                return False
            case BatchedEvaluationProposalStatus.APPROVED:
                match next_:
                    case BatchedEvaluationProposalStatus.REJECTED | BatchedEvaluationProposalStatus.WITHDRAWN:
                        return True
                return False
            case BatchedEvaluationProposalStatus.REJECTED:
                match next_:
                    case BatchedEvaluationProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedEvaluationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched evaluation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) + float(self.batch_size), 2)

    def copy(self) -> BatchedEvaluationProposal:
        return BatchedEvaluationProposal(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            batch_size=self.batch_size,
            model_id=self.model_id,
            window_days=self.window_days,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            grace_days=self.grace_days,
            summary=self.summary,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_evaluation_proposal(code: str, label: str) -> BatchedEvaluationProposal:
    """Starts a batched evaluation proposal in status proposed."""
    return BatchedEvaluationProposal(
        code=code,
        label=label,
        accuracy=0.0,
        batch_size=0,
        model_id="",
        window_days=0,
        updated_at=0,
        dataset_id="",
        grace_days=0,
        summary="",
        archived=False,
        status=BatchedEvaluationProposalStatus.PROPOSED,
    )


class BatchedEvaluationProposalStore(Protocol):
    """Keeps batched evaluation proposals by code."""

    def find(self, code: str) -> BatchedEvaluationProposal | None: ...

    def save(self, item: BatchedEvaluationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedEvaluationProposal]: ...


@dataclass
class MemoryBatchedEvaluationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedEvaluationProposal]
    order: list[str]

    def find(self, code: str) -> BatchedEvaluationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedEvaluationProposal) -> None:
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

    def list(self) -> list[BatchedEvaluationProposal]:
        out: list[BatchedEvaluationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_evaluation_proposal_store() -> BatchedEvaluationProposalStore:
    return MemoryBatchedEvaluationProposalStore(items={}, order=[])


@dataclass
class CachedBatchedEvaluationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedEvaluationProposalStore
    entries: dict[str, BatchedEvaluationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedEvaluationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedEvaluationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedEvaluationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedEvaluationProposal]:
        return self.inner.list()


def new_cached_batched_evaluation_proposal_store(
    inner: MemoryBatchedEvaluationProposalStore,
    ttl: int,
    clock: Clock,
) -> BatchedEvaluationProposalStore:
    return CachedBatchedEvaluationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedEvaluationProposalQuery:
    """Selects batched evaluation proposals. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedEvaluationProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedEvaluationProposal]) -> list[BatchedEvaluationProposal]:
        matched: list[BatchedEvaluationProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_evaluation_proposals(
    store: BatchedEvaluationProposalStore,
    query: BatchedEvaluationProposalQuery,
) -> list[BatchedEvaluationProposal]:
    return query.apply(store.list())


class BatchedEvaluationProposalAdjuster(Protocol):
    """One step of the batched evaluation proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedEvaluationProposal, value: float) -> float: ...


@dataclass
class CapBatchedEvaluationProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedEvaluationProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedEvaluationProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedEvaluationProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedEvaluationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedEvaluationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedEvaluationProposalEngine:
    """Runs the batched evaluation proposal steps in order and keeps a trace of each."""

    steps: list[BatchedEvaluationProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedEvaluationProposal) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[BatchedEvaluationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_evaluation_proposal_engine(flags: Registry) -> BatchedEvaluationProposalEngine:
    return BatchedEvaluationProposalEngine(
        steps=[CapBatchedEvaluationProposalAdjuster(cap=1747.0), FlaggedBatchedEvaluationProposalAdjuster(flags=flags, flag="batched-evaluation-proposal-strict", percent=-0.9), PercentBatchedEvaluationProposalAdjuster(percent=7.7)],
        trace=[],
        floor=2.7,
        ceiling=54204.5,
    )


@dataclass
class BatchedEvaluationProposalReport:
    """Totals of batched evaluation proposals by label."""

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


def build_batched_evaluation_proposal_report(
    title: str,
    items: list[BatchedEvaluationProposal],
    clock: Clock,
) -> BatchedEvaluationProposalReport:
    groups: dict[str, list[BatchedEvaluationProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedEvaluationProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BatchedEvaluationProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_evaluation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_batched_evaluation_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_evaluation_proposal_code(code: str) -> str:
    """Puts a batched evaluation proposal code in its canonical BEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEP-"):
        return clean
    return f"BEP-{clean.replace(' ', '-')}"


def batched_evaluation_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97699.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97699.0:
            break
        spent += amount
        accepted += 1
    return accepted
