"""Batched deployment ledgers: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedDeploymentLedgerStatus(StrEnum):
    """Where a batched deployment ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedDeploymentLedger:
    """A batched deployment ledger. Its code is unique within a tenant."""

    code: str
    label: str
    dataset_id: str
    sequence: int
    owner_team: str
    pinned: bool
    status: BatchedDeploymentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDeploymentLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedDeploymentLedgerStatus) -> bool:
        match self.status:
            case BatchedDeploymentLedgerStatus.DRAFT:
                return next_ == BatchedDeploymentLedgerStatus.PENDING or next_ == BatchedDeploymentLedgerStatus.CLOSED
            case BatchedDeploymentLedgerStatus.PENDING:
                match next_:
                    case BatchedDeploymentLedgerStatus.ACTIVE:
                        return True
                return False
            case BatchedDeploymentLedgerStatus.ACTIVE:
                return next_ == BatchedDeploymentLedgerStatus.SUSPENDED or next_ == BatchedDeploymentLedgerStatus.CLOSED
            case BatchedDeploymentLedgerStatus.SUSPENDED:
                match next_:
                    case BatchedDeploymentLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDeploymentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched deployment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched deployment ledger'} {self.code}"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> BatchedDeploymentLedger:
        return BatchedDeploymentLedger(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            sequence=self.sequence,
            owner_team=self.owner_team,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_deployment_ledger(code: str, label: str) -> BatchedDeploymentLedger:
    """Starts a batched deployment ledger in status draft."""
    return BatchedDeploymentLedger(
        code=code,
        label=label,
        dataset_id="",
        sequence=0,
        owner_team="",
        pinned=False,
        status=BatchedDeploymentLedgerStatus.DRAFT,
    )


class BatchedDeploymentLedgerRule(Protocol):
    """A rule a batched deployment ledger must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDeploymentLedger) -> list[str]: ...


@dataclass
class BatchedDeploymentLedgerRequiredLabelRule:
    message: str

    def check(self, item: BatchedDeploymentLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentLedgerRequiredCodeRule:
    message: str

    def check(self, item: BatchedDeploymentLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentLedgerRequiredOwnerTeamRule:
    message: str

    def check(self, item: BatchedDeploymentLedger) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDeploymentLedgerOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedDeploymentLedger) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeploymentLedgerLabelLengthRule:
    max_length: int

    def check(self, item: BatchedDeploymentLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeploymentLedgerCodeLengthRule:
    max_length: int

    def check(self, item: BatchedDeploymentLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDeploymentLedgerValidator:
    """Runs every rule of a batched deployment ledger."""

    rules: list[BatchedDeploymentLedgerRule]

    def validate(self, item: BatchedDeploymentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDeploymentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDeploymentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_deployment_ledger_validator() -> BatchedDeploymentLedgerValidator:
    return BatchedDeploymentLedgerValidator(
        rules=[BatchedDeploymentLedgerRequiredLabelRule(message="batched deployment ledger needs an entry"), BatchedDeploymentLedgerRequiredCodeRule(message="batched deployment ledger needs this field"), BatchedDeploymentLedgerRequiredOwnerTeamRule(message="batched deployment ledger needs a value"), BatchedDeploymentLedgerOwnerTeamLengthRule(max_length=120), BatchedDeploymentLedgerLabelLengthRule(max_length=80), BatchedDeploymentLedgerCodeLengthRule(max_length=64)],
    )


class BatchedDeploymentLedgerStore(Protocol):
    """Keeps batched deployment ledgers by code."""

    def find(self, code: str) -> BatchedDeploymentLedger | None: ...

    def save(self, item: BatchedDeploymentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDeploymentLedger]: ...


@dataclass
class MemoryBatchedDeploymentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDeploymentLedger]
    order: list[str]

    def find(self, code: str) -> BatchedDeploymentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDeploymentLedger) -> None:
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

    def list(self) -> list[BatchedDeploymentLedger]:
        out: list[BatchedDeploymentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_deployment_ledger_store() -> BatchedDeploymentLedgerStore:
    return MemoryBatchedDeploymentLedgerStore(items={}, order=[])


@dataclass
class CachedBatchedDeploymentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDeploymentLedgerStore
    entries: dict[str, BatchedDeploymentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDeploymentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDeploymentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDeploymentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDeploymentLedger]:
        return self.inner.list()


def new_cached_batched_deployment_ledger_store(
    inner: MemoryBatchedDeploymentLedgerStore,
    ttl: int,
    clock: Clock,
) -> BatchedDeploymentLedgerStore:
    return CachedBatchedDeploymentLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDeploymentLedgerQuery:
    """Selects batched deployment ledgers. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDeploymentLedger) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDeploymentLedger]) -> list[BatchedDeploymentLedger]:
        matched: list[BatchedDeploymentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_deployment_ledgers(
    store: BatchedDeploymentLedgerStore,
    query: BatchedDeploymentLedgerQuery,
) -> list[BatchedDeploymentLedger]:
    return query.apply(store.list())


class BatchedDeploymentLedgerStep(Protocol):
    """One step of the batched deployment ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float: ...


@dataclass
class PercentBatchedDeploymentLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedDeploymentLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedDeploymentLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedDeploymentLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedDeploymentLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedDeploymentLedgerSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: BatchedDeploymentLedger, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class BatchedDeploymentLedgerEngine:
    """Runs the batched deployment ledger steps in order and keeps a trace of each."""

    steps: list[BatchedDeploymentLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedDeploymentLedger) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[BatchedDeploymentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_deployment_ledger_engine() -> BatchedDeploymentLedgerEngine:
    return BatchedDeploymentLedgerEngine(
        steps=[PercentBatchedDeploymentLedgerAdjuster(percent=-2.8), TieredBatchedDeploymentLedgerAdjuster(bounds=[6542.0, 7113.0], rates=[0.98, 0.93]), MinimumBatchedDeploymentLedgerAdjuster(minimum=29.6), RoundingBatchedDeploymentLedgerAdjuster(step=0.25), CapBatchedDeploymentLedgerAdjuster(cap=37614.0), BatchedDeploymentLedgerSequenceOffsetAdjuster(weight=0.36)],
        trace=[],
        floor=0.3,
        ceiling=40445.7,
    )


@dataclass
class BatchedDeploymentLedgerView:
    """How screens and exports show a batched deployment ledger."""

    code: str
    label: str
    dataset_id: str
    sequence_text: str
    owner_team_text: str
    pinned_text: str
    status_label: str


def to_batched_deployment_ledger_view(item: BatchedDeploymentLedger) -> BatchedDeploymentLedgerView:
    return BatchedDeploymentLedgerView(
        code=item.code,
        label=item.label,
        dataset_id=item.dataset_id,
        sequence_text=str(item.sequence),
        owner_team_text=item.owner_team,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_deployment_ledger_views(items: list[BatchedDeploymentLedger]) -> list[BatchedDeploymentLedgerView]:
    views: list[BatchedDeploymentLedgerView] = []
    for item in items:
        views.append(to_batched_deployment_ledger_view(item))
    return views


def sum_batched_deployment_ledger_view(view: BatchedDeploymentLedgerView) -> float:
    parsed_sequence = int(view.sequence_text)
    return float(parsed_sequence)


@dataclass
class BatchedDeploymentLedgerReport:
    """Totals of batched deployment ledgers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_deployment_ledger_report(
    title: str,
    items: list[BatchedDeploymentLedger],
    clock: Clock,
) -> BatchedDeploymentLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedDeploymentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_deployment_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_deployment_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
