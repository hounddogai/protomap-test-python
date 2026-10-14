"""Batched cell run proposals: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_quota.default_cell_run_summary import (
    classify_default_cell_run_summary,
)
from acme_data.domains.notebooks.cell_run.run_quota.global_cell_run_quota import GlobalCellRunQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedCellRunProposalStatus(StrEnum):
    """Where a batched cell run proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedCellRunProposal:
    """The record of a batched cell run proposal and its current status."""

    code: str
    label: str
    sample_rate: float
    contact_email: str
    owner_team: str
    partition: str
    checksum: str
    feature_name: str
    maximum: float
    status: BatchedCellRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCellRunProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedCellRunProposalStatus) -> bool:
        match self.status:
            case BatchedCellRunProposalStatus.IDLE:
                match next_:
                    case BatchedCellRunProposalStatus.STOPPED:
                        return True
                return False
            case BatchedCellRunProposalStatus.WARMING:
                return next_ == BatchedCellRunProposalStatus.DRAINING or next_ == BatchedCellRunProposalStatus.STOPPED
            case BatchedCellRunProposalStatus.READY:
                return next_ == BatchedCellRunProposalStatus.DRAINING or next_ == BatchedCellRunProposalStatus.STOPPED
            case BatchedCellRunProposalStatus.DRAINING:
                return next_ == BatchedCellRunProposalStatus.STOPPED
        return False

    def move_to(self, next_: BatchedCellRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cell run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(self.maximum - self.sample_rate, 2)

    def copy(self) -> BatchedCellRunProposal:
        return BatchedCellRunProposal(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            contact_email=self.contact_email,
            owner_team=self.owner_team,
            partition=self.partition,
            checksum=self.checksum,
            feature_name=self.feature_name,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_cell_run_proposal(code: str, label: str) -> BatchedCellRunProposal:
    """Starts a batched cell run proposal in status idle."""
    return BatchedCellRunProposal(
        code=code,
        label=label,
        sample_rate=0.0,
        contact_email="",
        owner_team="",
        partition="",
        checksum="",
        feature_name="",
        maximum=0.0,
        status=BatchedCellRunProposalStatus.IDLE,
    )


class BatchedCellRunProposalRule(Protocol):
    """A rule a batched cell run proposal must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCellRunProposal) -> list[str]: ...


@dataclass
class BatchedCellRunProposalOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedCellRunProposal) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCellRunProposalRequiredLabelRule:
    message: str

    def check(self, item: BatchedCellRunProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunProposalRequiredCodeRule:
    message: str

    def check(self, item: BatchedCellRunProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCellRunProposalSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedCellRunProposal) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedCellRunProposalValidator:
    """Runs every rule of a batched cell run proposal."""

    rules: list[BatchedCellRunProposalRule]

    def validate(self, item: BatchedCellRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedCellRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCellRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cell_run_proposal_validator() -> BatchedCellRunProposalValidator:
    return BatchedCellRunProposalValidator(
        rules=[BatchedCellRunProposalOwnerTeamLengthRule(max_length=86400), BatchedCellRunProposalRequiredLabelRule(message="batched cell run proposal needs this field"), BatchedCellRunProposalRequiredCodeRule(message="batched cell run proposal needs an entry"), BatchedCellRunProposalSampleRateRangeRule(min=1.4, max=1531.1)],
    )


class BatchedCellRunProposalStore(Protocol):
    """Keeps batched cell run proposals by code."""

    def find(self, code: str) -> BatchedCellRunProposal | None: ...

    def save(self, item: BatchedCellRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCellRunProposal]: ...


@dataclass
class MemoryBatchedCellRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCellRunProposal]
    order: list[str]

    def find(self, code: str) -> BatchedCellRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCellRunProposal) -> None:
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

    def list(self) -> list[BatchedCellRunProposal]:
        out: list[BatchedCellRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_cell_run_proposal_store() -> BatchedCellRunProposalStore:
    return MemoryBatchedCellRunProposalStore(items={}, order=[])


@dataclass
class CachedBatchedCellRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCellRunProposalStore
    entries: dict[str, BatchedCellRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCellRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCellRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCellRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCellRunProposal]:
        return self.inner.list()


def new_cached_batched_cell_run_proposal_store(
    inner: MemoryBatchedCellRunProposalStore,
    ttl: int,
    clock: Clock,
) -> BatchedCellRunProposalStore:
    return CachedBatchedCellRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCellRunProposalQuery:
    """Selects batched cell run proposals. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCellRunProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCellRunProposal]) -> list[BatchedCellRunProposal]:
        matched: list[BatchedCellRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_cell_run_proposals(
    store: BatchedCellRunProposalStore,
    query: BatchedCellRunProposalQuery,
) -> list[BatchedCellRunProposal]:
    return query.apply(store.list())


class BatchedCellRunProposalStep(Protocol):
    """One step of the batched cell run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCellRunProposal, value: float) -> float: ...


@dataclass
class MinimumBatchedCellRunProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCellRunProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedCellRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCellRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedCellRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedCellRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamBatchedCellRunProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedCellRunProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedCellRunProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCellRunProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedCellRunProposalEngine:
    """Runs the batched cell run proposal steps in order and keeps a trace of each."""

    steps: list[BatchedCellRunProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedCellRunProposal) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[BatchedCellRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_cell_run_proposal_engine() -> BatchedCellRunProposalEngine:
    return BatchedCellRunProposalEngine(
        steps=[MinimumBatchedCellRunProposalAdjuster(minimum=4.4), RoundingBatchedCellRunProposalAdjuster(step=0.5), CapBatchedCellRunProposalAdjuster(cap=2720.0), OwnerTeamBatchedCellRunProposalAdjuster(factors={"retail": 0.96, "west": 1.02}), PercentBatchedCellRunProposalAdjuster(percent=-11.2)],
        trace=[],
        floor=2.9,
        ceiling=96746.0,
    )


@dataclass
class BatchedCellRunProposalView:
    """How screens and exports show a batched cell run proposal."""

    code: str
    label: str
    sample_rate: str
    contact_email: str
    owner_team: str
    partition: str
    checksum_text: str
    feature_name: str
    maximum_text: str
    status_label: str


def to_batched_cell_run_proposal_view(item: BatchedCellRunProposal) -> BatchedCellRunProposalView:
    return BatchedCellRunProposalView(
        code=item.code,
        label=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        contact_email=item.contact_email,
        owner_team=truncate(item.owner_team, 64),
        partition=item.partition,
        checksum_text=item.checksum,
        feature_name=item.feature_name,
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cell_run_proposal_views(items: list[BatchedCellRunProposal]) -> list[BatchedCellRunProposalView]:
    views: list[BatchedCellRunProposalView] = []
    for item in items:
        views.append(to_batched_cell_run_proposal_view(item))
    return views


def sum_batched_cell_run_proposal_view(view: BatchedCellRunProposalView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_maximum = float(view.maximum_text)
    return parsed_sample_rate + parsed_maximum


@dataclass
class BatchedCellRunProposalReport:
    """Totals of batched cell run proposals by owner team."""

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


def build_batched_cell_run_proposal_report(
    title: str,
    items: list[BatchedCellRunProposal],
    clock: Clock,
) -> BatchedCellRunProposalReport:
    groups: dict[str, list[BatchedCellRunProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCellRunProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return BatchedCellRunProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedCellRunProposalCoordinator:
    """Moves batched cell run proposals through their life cycle and keeps a journal of what it did."""

    store: BatchedCellRunProposalStore
    validator: BatchedCellRunProposalValidator
    clock: Clock
    journal: list[str]
    engine: BatchedCellRunProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCellRunProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCellRunProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched cell run proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_cell_run_proposal_coordinator(
    store: BatchedCellRunProposalStore,
    clock: Clock,
) -> BatchedCellRunProposalCoordinator:
    return BatchedCellRunProposalCoordinator(
        store=store,
        validator=default_batched_cell_run_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_cell_run_proposal_engine(),
    )


def probe_batched_cell_run_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-cell-run-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_cell_run_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_cell_run_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_cell_run_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33678.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33678.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_cell_run_quotas_for_proposal(items: list[GlobalCellRunQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_cell_run_proposals_from_quota(items: list[GlobalCellRunQuota]) -> list[BatchedCellRunProposal]:
    out: list[BatchedCellRunProposal] = []
    for item in items:
        derived = new_batched_cell_run_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_batched_cell_run_proposal(item: BatchedCellRunProposal) -> str:
    return classify_default_cell_run_summary(item.weighted_total())
