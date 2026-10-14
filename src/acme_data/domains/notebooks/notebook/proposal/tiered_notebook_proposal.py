"""Tiered notebook proposals: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.override_item.manual_schedule_override import (
    manual_schedule_override_bucket,
)
from acme_data.domains.notebooks.schedule.override_item.scheduled_schedule_item import ScheduledScheduleItem
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredNotebookProposalStatus(StrEnum):
    """Where a tiered notebook proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredNotebookProposal:
    """One tiered notebook proposal, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    column: str
    approved: bool
    grace_days: int
    job_id: str
    status: TieredNotebookProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredNotebookProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredNotebookProposalStatus) -> bool:
        match self.status:
            case TieredNotebookProposalStatus.PROPOSED:
                return next_ == TieredNotebookProposalStatus.APPROVED
            case TieredNotebookProposalStatus.APPROVED:
                match next_:
                    case TieredNotebookProposalStatus.REJECTED | TieredNotebookProposalStatus.WITHDRAWN:
                        return True
                return False
            case TieredNotebookProposalStatus.REJECTED:
                return next_ == TieredNotebookProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredNotebookProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered notebook proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered notebook proposal'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) + float(self.capacity), 2)

    def copy(self) -> TieredNotebookProposal:
        return TieredNotebookProposal(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            column=self.column,
            approved=self.approved,
            grace_days=self.grace_days,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_notebook_proposal(code: str, label: str) -> TieredNotebookProposal:
    """Starts a tiered notebook proposal in status proposed."""
    return TieredNotebookProposal(
        code=code,
        label=label,
        capacity=0,
        column="",
        approved=False,
        grace_days=0,
        job_id="",
        status=TieredNotebookProposalStatus.PROPOSED,
    )


class TieredNotebookProposalRule(Protocol):
    """A rule a tiered notebook proposal must pass. Check returns its problems, or none."""

    def check(self, item: TieredNotebookProposal) -> list[str]: ...


@dataclass
class TieredNotebookProposalRequiredJobIdRule:
    message: str

    def check(self, item: TieredNotebookProposal) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredNotebookProposalCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredNotebookProposal) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredNotebookProposalColumnLengthRule:
    max_length: int

    def check(self, item: TieredNotebookProposal) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredNotebookProposalValidator:
    """Runs every rule of a tiered notebook proposal."""

    rules: list[TieredNotebookProposalRule]

    def validate(self, item: TieredNotebookProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredNotebookProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredNotebookProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_notebook_proposal_validator() -> TieredNotebookProposalValidator:
    return TieredNotebookProposalValidator(
        rules=[TieredNotebookProposalRequiredJobIdRule(message="tiered notebook proposal needs an entry"), TieredNotebookProposalCapacityRangeRule(min=32, max=3600), TieredNotebookProposalColumnLengthRule(max_length=120)],
    )


class TieredNotebookProposalStore(Protocol):
    """Keeps tiered notebook proposals by code."""

    def find(self, code: str) -> TieredNotebookProposal | None: ...

    def save(self, item: TieredNotebookProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredNotebookProposal]: ...


@dataclass
class MemoryTieredNotebookProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredNotebookProposal]
    order: list[str]

    def find(self, code: str) -> TieredNotebookProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredNotebookProposal) -> None:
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

    def list(self) -> list[TieredNotebookProposal]:
        out: list[TieredNotebookProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_notebook_proposal_store() -> TieredNotebookProposalStore:
    return MemoryTieredNotebookProposalStore(items={}, order=[])


@dataclass
class CachedTieredNotebookProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredNotebookProposalStore
    entries: dict[str, TieredNotebookProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredNotebookProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredNotebookProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredNotebookProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredNotebookProposal]:
        return self.inner.list()


def new_cached_tiered_notebook_proposal_store(
    inner: MemoryTieredNotebookProposalStore,
    ttl: int,
    clock: Clock,
) -> TieredNotebookProposalStore:
    return CachedTieredNotebookProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredNotebookProposalQuery:
    """Selects tiered notebook proposals. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredNotebookProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredNotebookProposal]) -> list[TieredNotebookProposal]:
        matched: list[TieredNotebookProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_notebook_proposals(
    store: TieredNotebookProposalStore,
    query: TieredNotebookProposalQuery,
) -> list[TieredNotebookProposal]:
    return query.apply(store.list())


class TieredNotebookProposalStep(Protocol):
    """One step of the tiered notebook proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredNotebookProposal, value: float) -> float: ...


@dataclass
class MinimumTieredNotebookProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredNotebookProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredNotebookProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredNotebookProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredNotebookProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredNotebookProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredNotebookProposalCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: TieredNotebookProposal, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapTieredNotebookProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredNotebookProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredNotebookProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredNotebookProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookProposalEngine:
    """Runs the tiered notebook proposal steps in order and keeps a trace of each."""

    steps: list[TieredNotebookProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredNotebookProposal) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[TieredNotebookProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_notebook_proposal_engine() -> TieredNotebookProposalEngine:
    return TieredNotebookProposalEngine(
        steps=[MinimumTieredNotebookProposalAdjuster(minimum=22.6), TieredTieredNotebookProposalAdjuster(bounds=[5590.0, 6841.0], rates=[1.12, 1.12]), RoundingTieredNotebookProposalAdjuster(step=0.1), TieredNotebookProposalCapacityOffsetAdjuster(weight=0.76), CapTieredNotebookProposalAdjuster(cap=34891.0), PercentTieredNotebookProposalAdjuster(percent=-14.9)],
        trace=[],
        floor=2.2,
        ceiling=22854.3,
    )


@dataclass
class TieredNotebookProposalManager:
    """Moves tiered notebook proposals through their life cycle and keeps a journal of what it did."""

    store: TieredNotebookProposalStore
    validator: TieredNotebookProposalValidator
    clock: Clock
    journal: list[str]
    engine: TieredNotebookProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered notebook proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredNotebookProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered notebook proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredNotebookProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered notebook proposal {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_tiered_notebook_proposal_manager(
    store: TieredNotebookProposalStore,
    clock: Clock,
) -> TieredNotebookProposalManager:
    return TieredNotebookProposalManager(
        store=store,
        validator=default_tiered_notebook_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_notebook_proposal_engine(),
    )


def tiered_notebook_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48862.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48862.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_notebook_proposal(score: float) -> str:
    """Names the band a tiered notebook proposal score falls in."""
    if score < 5.9:
        return "elevated"
    if score < 56.5:
        return "minimal"
    return "ok"


def summarize_scheduled_schedule_items_for_proposal(items: list[ScheduledScheduleItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_tiered_notebook_proposals_from_item(items: list[ScheduledScheduleItem]) -> list[TieredNotebookProposal]:
    out: list[TieredNotebookProposal] = []
    for item in items:
        derived = new_tiered_notebook_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_tiered_notebook_proposal_extra(item: TieredNotebookProposal) -> str:
    return manual_schedule_override_bucket(item.adjusted_exposure())
