"""Steward proposals: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.summary.glossary_term_summary import glossary_term_summary_weight
from acme_data.domains.catalogops.glossary_term.summary.weighted_glossary_term_baseline import (
    WeightedGlossaryTermBaseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StewardProposalStatus(StrEnum):
    """Where a steward proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardProposal:
    """A steward proposal. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    feature_name: str
    summary: str
    quantity: int
    status: StewardProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardProposalStatus) -> bool:
        match self.status:
            case StewardProposalStatus.PLANNED:
                match next_:
                    case StewardProposalStatus.IN_PROGRESS | StewardProposalStatus.COMPLETED:
                        return True
                return False
            case StewardProposalStatus.SCHEDULED:
                return next_ == StewardProposalStatus.IN_PROGRESS or next_ == StewardProposalStatus.COMPLETED
            case StewardProposalStatus.IN_PROGRESS:
                match next_:
                    case StewardProposalStatus.COMPLETED | StewardProposalStatus.CANCELLED:
                        return True
                return False
            case StewardProposalStatus.COMPLETED:
                match next_:
                    case StewardProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> StewardProposal:
        return StewardProposal(
            code=self.code,
            name=self.name,
            notes=self.notes,
            feature_name=self.feature_name,
            summary=self.summary,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_proposal(code: str, name: str) -> StewardProposal:
    """Starts a steward proposal in status planned."""
    return StewardProposal(
        code=code,
        name=name,
        notes="",
        feature_name="",
        summary="",
        quantity=0,
        status=StewardProposalStatus.PLANNED,
    )


class StewardProposalRule(Protocol):
    """A rule a steward proposal must pass. Check returns its problems, or none."""

    def check(self, item: StewardProposal) -> list[str]: ...


@dataclass
class StewardProposalRequiredFeatureNameRule:
    message: str

    def check(self, item: StewardProposal) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardProposalFeatureNameLengthRule:
    max_length: int

    def check(self, item: StewardProposal) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardProposalNotesLengthRule:
    max_length: int

    def check(self, item: StewardProposal) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardProposalNameLengthRule:
    max_length: int

    def check(self, item: StewardProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardProposalQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StewardProposal) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StewardProposalValidator:
    """Runs every rule of a steward proposal."""

    rules: list[StewardProposalRule]

    def validate(self, item: StewardProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_proposal_validator() -> StewardProposalValidator:
    return StewardProposalValidator(
        rules=[StewardProposalRequiredFeatureNameRule(message="steward proposal needs an entry"), StewardProposalFeatureNameLengthRule(max_length=64), StewardProposalNotesLengthRule(max_length=16), StewardProposalNameLengthRule(max_length=16), StewardProposalQuantityRangeRule(min=1000, max=86400)],
    )


class StewardProposalStore(Protocol):
    """Keeps steward proposals by code."""

    def find(self, code: str) -> StewardProposal | None: ...

    def save(self, item: StewardProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardProposal]: ...


@dataclass
class MemoryStewardProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardProposal]
    order: list[str]

    def find(self, code: str) -> StewardProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardProposal) -> None:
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

    def list(self) -> list[StewardProposal]:
        out: list[StewardProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_proposal_store() -> StewardProposalStore:
    return MemoryStewardProposalStore(items={}, order=[])


@dataclass
class CachedStewardProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardProposalStore
    entries: dict[str, StewardProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardProposal]:
        return self.inner.list()


def new_cached_steward_proposal_store(
    inner: MemoryStewardProposalStore,
    ttl: int,
    clock: Clock,
) -> StewardProposalStore:
    return CachedStewardProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardProposalQuery:
    """Selects steward proposals. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardProposal]) -> list[StewardProposal]:
        matched: list[StewardProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_proposals(store: StewardProposalStore, query: StewardProposalQuery) -> list[StewardProposal]:
    return query.apply(store.list())


class StewardProposalFactor(Protocol):
    """One step of the steward proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardProposal, value: float) -> float: ...


@dataclass
class FlaggedStewardProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStewardProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameStewardProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StewardProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardProposalEngine:
    """Runs the steward proposal steps in order and keeps a trace of each."""

    steps: list[StewardProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardProposal) -> float:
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

    def evaluate_all(self, items: list[StewardProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_proposal_engine(flags: Registry) -> StewardProposalEngine:
    return StewardProposalEngine(
        steps=[FlaggedStewardProposalAdjuster(flags=flags, flag="steward-proposal-default", percent=-0.2), MinimumStewardProposalAdjuster(minimum=0.0), NameStewardProposalAdjuster(factors={"south": 1.39, "retail": 1.37})],
        trace=[],
        floor=0.1,
        ceiling=11789.2,
    )


@dataclass
class StewardProposalView:
    """How screens and exports show a steward proposal."""

    code: str
    name: str
    notes: str
    feature_name: str
    summary: str
    quantity: str
    status_label: str


def to_steward_proposal_view(item: StewardProposal) -> StewardProposalView:
    return StewardProposalView(
        code=truncate(item.code, 40),
        name=item.name,
        notes=item.notes,
        feature_name=item.feature_name,
        summary=truncate(item.summary, 64),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_steward_proposal_views(items: list[StewardProposal]) -> list[StewardProposalView]:
    views: list[StewardProposalView] = []
    for item in items:
        views.append(to_steward_proposal_view(item))
    return views


def sum_steward_proposal_view(view: StewardProposalView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class StewardProposalService:
    """Moves steward proposals through their life cycle and keeps a journal of what it did."""

    store: StewardProposalStore
    validator: StewardProposalValidator
    clock: Clock
    journal: list[str]
    engine: StewardProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardProposalStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardProposalStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_steward_proposal_service(
    store: StewardProposalStore,
    clock: Clock,
    flags: Registry,
) -> StewardProposalService:
    return StewardProposalService(
        store=store,
        validator=default_steward_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_proposal_engine(flags),
    )


def steward_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def steward_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_glossary_term_baselines_for_proposal(
    items: list[WeightedGlossaryTermBaseline],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_steward_proposals_from_baseline(items: list[WeightedGlossaryTermBaseline]) -> list[StewardProposal]:
    out: list[StewardProposal] = []
    for item in items:
        derived = new_steward_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_steward_proposal(item: StewardProposal) -> float:
    return glossary_term_summary_weight(5, True)
