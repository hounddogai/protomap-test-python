"""Strict steward proposals: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.cycle.primary_steward_allocation import (
    PrimaryStewardAllocation,
    primary_steward_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictStewardProposalStatus(StrEnum):
    """Where a strict steward proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictStewardProposal:
    """One strict steward proposal, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    reviewer: str
    notes: str
    attributes: dict[str, str]
    contact_email: str
    score: float
    status: StrictStewardProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictStewardProposalStatus) -> bool:
        match self.status:
            case StrictStewardProposalStatus.OPEN:
                match next_:
                    case StrictStewardProposalStatus.IN_REVIEW:
                        return True
                return False
            case StrictStewardProposalStatus.IN_REVIEW:
                return next_ == StrictStewardProposalStatus.RESOLVED or next_ == StrictStewardProposalStatus.REOPENED
            case StrictStewardProposalStatus.RESOLVED:
                match next_:
                    case StrictStewardProposalStatus.REOPENED | StrictStewardProposalStatus.ARCHIVED:
                        return True
                return False
            case StrictStewardProposalStatus.REOPENED:
                return next_ == StrictStewardProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictStewardProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StrictStewardProposal:
        return StrictStewardProposal(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            reviewer=self.reviewer,
            notes=self.notes,
            attributes=self.attributes,
            contact_email=self.contact_email,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_steward_proposal(code: str, label: str) -> StrictStewardProposal:
    """Starts a strict steward proposal in status open."""
    return StrictStewardProposal(
        code=code,
        label=label,
        model_id="",
        reviewer="",
        notes="",
        attributes={},
        contact_email="",
        score=0.0,
        status=StrictStewardProposalStatus.OPEN,
    )


class StrictStewardProposalRule(Protocol):
    """A rule a strict steward proposal must pass. Check returns its problems, or none."""

    def check(self, item: StrictStewardProposal) -> list[str]: ...


@dataclass
class StrictStewardProposalModelIdLengthRule:
    max_length: int

    def check(self, item: StrictStewardProposal) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictStewardProposalScoreRangeRule:
    min: float
    max: float

    def check(self, item: StrictStewardProposal) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class StrictStewardProposalRequiredModelIdRule:
    message: str

    def check(self, item: StrictStewardProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardProposalCodeLengthRule:
    max_length: int

    def check(self, item: StrictStewardProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictStewardProposalRequiredReviewerRule:
    message: str

    def check(self, item: StrictStewardProposal) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardProposalValidator:
    """Runs every rule of a strict steward proposal."""

    rules: list[StrictStewardProposalRule]

    def validate(self, item: StrictStewardProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictStewardProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStewardProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_steward_proposal_validator() -> StrictStewardProposalValidator:
    return StrictStewardProposalValidator(
        rules=[StrictStewardProposalModelIdLengthRule(max_length=3600), StrictStewardProposalScoreRangeRule(min=6.8, max=3915.0), StrictStewardProposalRequiredModelIdRule(message="strict steward proposal needs an entry"), StrictStewardProposalCodeLengthRule(max_length=255), StrictStewardProposalRequiredReviewerRule(message="strict steward proposal needs a value")],
    )


class StrictStewardProposalStore(Protocol):
    """Keeps strict steward proposals by code."""

    def find(self, code: str) -> StrictStewardProposal | None: ...

    def save(self, item: StrictStewardProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictStewardProposal]: ...


@dataclass
class MemoryStrictStewardProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictStewardProposal]
    order: list[str]

    def find(self, code: str) -> StrictStewardProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictStewardProposal) -> None:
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

    def list(self) -> list[StrictStewardProposal]:
        out: list[StrictStewardProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_steward_proposal_store() -> StrictStewardProposalStore:
    return MemoryStrictStewardProposalStore(items={}, order=[])


@dataclass
class CachedStrictStewardProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictStewardProposalStore
    entries: dict[str, StrictStewardProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictStewardProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictStewardProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictStewardProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictStewardProposal]:
        return self.inner.list()


def new_cached_strict_steward_proposal_store(
    inner: MemoryStrictStewardProposalStore,
    ttl: int,
    clock: Clock,
) -> StrictStewardProposalStore:
    return CachedStrictStewardProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictStewardProposalQuery:
    """Selects strict steward proposals. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictStewardProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictStewardProposal]) -> list[StrictStewardProposal]:
        matched: list[StrictStewardProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_steward_proposals(
    store: StrictStewardProposalStore,
    query: StrictStewardProposalQuery,
) -> list[StrictStewardProposal]:
    return query.apply(store.list())


class StrictStewardProposalModifier(Protocol):
    """One step of the strict steward proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStewardProposal, value: float) -> float: ...


@dataclass
class CapStrictStewardProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictStewardProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictStewardProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictStewardProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictStewardProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictStewardProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictStewardProposalEngine:
    """Runs the strict steward proposal steps in order and keeps a trace of each."""

    steps: list[StrictStewardProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictStewardProposal) -> float:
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

    def evaluate_all(self, items: list[StrictStewardProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_steward_proposal_engine() -> StrictStewardProposalEngine:
    return StrictStewardProposalEngine(
        steps=[CapStrictStewardProposalAdjuster(cap=49716.0), TieredStrictStewardProposalAdjuster(bounds=[2617.0, 6100.0, 7662.0, 7955.0], rates=[1.06, 1.09, 0.94, 1.05]), MinimumStrictStewardProposalAdjuster(minimum=1.9)],
        trace=[],
        floor=3.9,
        ceiling=39023.6,
    )


@dataclass
class StrictStewardProposalView:
    """How screens and exports show a strict steward proposal."""

    code: str
    label: str
    model_id_text: str
    reviewer: str
    notes: str
    contact_email: str
    score_text: str
    status_label: str


def to_strict_steward_proposal_view(item: StrictStewardProposal) -> StrictStewardProposalView:
    return StrictStewardProposalView(
        code=item.code,
        label=item.label,
        model_id_text=item.model_id,
        reviewer=truncate(item.reviewer, 120),
        notes=item.notes,
        contact_email=item.contact_email,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_steward_proposal_views(items: list[StrictStewardProposal]) -> list[StrictStewardProposalView]:
    views: list[StrictStewardProposalView] = []
    for item in items:
        views.append(to_strict_steward_proposal_view(item))
    return views


def sum_strict_steward_proposal_view(view: StrictStewardProposalView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class StrictStewardProposalReport:
    """Totals of strict steward proposals by label."""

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


def build_strict_steward_proposal_report(
    title: str,
    items: list[StrictStewardProposal],
    clock: Clock,
) -> StrictStewardProposalReport:
    groups: dict[str, list[StrictStewardProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictStewardProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictStewardProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictStewardProposalWorkflow:
    """Moves strict steward proposals through their life cycle and keeps a journal of what it did."""

    store: StrictStewardProposalStore
    validator: StrictStewardProposalValidator
    clock: Clock
    journal: list[str]
    engine: StrictStewardProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictStewardProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictStewardProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict steward proposal {code} not found")
        result = self.engine.price(item)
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


def new_strict_steward_proposal_workflow(
    store: StrictStewardProposalStore,
    clock: Clock,
) -> StrictStewardProposalWorkflow:
    return StrictStewardProposalWorkflow(
        store=store,
        validator=default_strict_steward_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_steward_proposal_engine(),
    )


def strict_steward_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def strict_steward_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def strict_steward_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_steward_allocations_for_proposal(items: list[PrimaryStewardAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_strict_steward_proposals_from_allocation(
    items: list[PrimaryStewardAllocation],
) -> list[StrictStewardProposal]:
    out: list[StrictStewardProposal] = []
    for item in items:
        derived = new_strict_steward_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_strict_steward_proposal(item: StrictStewardProposal) -> str:
    return primary_steward_allocation_bucket(item.measured_value())
