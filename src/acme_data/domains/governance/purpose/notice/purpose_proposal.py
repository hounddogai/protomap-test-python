"""Purpose proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeProposalStatus(StrEnum):
    """Where a purpose proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PurposeProposal:
    """The record of a purpose proposal and its current status."""

    code: str
    label: str
    tags: list[str]
    budget: float
    job_id: str
    status: PurposeProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PurposeProposalStatus) -> bool:
        match self.status:
            case PurposeProposalStatus.PROPOSED:
                match next_:
                    case PurposeProposalStatus.APPROVED | PurposeProposalStatus.REJECTED:
                        return True
                return False
            case PurposeProposalStatus.APPROVED:
                return next_ == PurposeProposalStatus.WITHDRAWN
            case PurposeProposalStatus.REJECTED:
                match next_:
                    case PurposeProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> PurposeProposal:
        return PurposeProposal(
            code=self.code,
            label=self.label,
            tags=self.tags,
            budget=self.budget,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_purpose_proposal(code: str, label: str) -> PurposeProposal:
    """Starts a purpose proposal in status proposed."""
    return PurposeProposal(
        code=code,
        label=label,
        tags=[],
        budget=0.0,
        job_id="",
        status=PurposeProposalStatus.PROPOSED,
    )


class PurposeProposalRule(Protocol):
    """A rule a purpose proposal must pass. Check returns its problems, or none."""

    def check(self, item: PurposeProposal) -> list[str]: ...


@dataclass
class PurposeProposalCodeLengthRule:
    max_length: int

    def check(self, item: PurposeProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeProposalRequiredJobIdRule:
    message: str

    def check(self, item: PurposeProposal) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PurposeProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class PurposeProposalJobIdLengthRule:
    max_length: int

    def check(self, item: PurposeProposal) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeProposalRequiredLabelRule:
    message: str

    def check(self, item: PurposeProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeProposalValidator:
    """Runs every rule of a purpose proposal."""

    rules: list[PurposeProposalRule]

    def validate(self, item: PurposeProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_proposal_validator() -> PurposeProposalValidator:
    return PurposeProposalValidator(
        rules=[PurposeProposalCodeLengthRule(max_length=64), PurposeProposalRequiredJobIdRule(message="purpose proposal needs this field"), PurposeProposalAllowedLabelRule(allowed=["fallback", "batched", "adaptive"]), PurposeProposalJobIdLengthRule(max_length=3600), PurposeProposalRequiredLabelRule(message="purpose proposal needs this field")],
    )


class PurposeProposalStore(Protocol):
    """Keeps purpose proposals by code."""

    def find(self, code: str) -> PurposeProposal | None: ...

    def save(self, item: PurposeProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeProposal]: ...


@dataclass
class MemoryPurposeProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeProposal]
    order: list[str]

    def find(self, code: str) -> PurposeProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeProposal) -> None:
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

    def list(self) -> list[PurposeProposal]:
        out: list[PurposeProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_proposal_store() -> PurposeProposalStore:
    return MemoryPurposeProposalStore(items={}, order=[])


@dataclass
class CachedPurposeProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeProposalStore
    entries: dict[str, PurposeProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeProposal]:
        return self.inner.list()


def new_cached_purpose_proposal_store(
    inner: MemoryPurposeProposalStore,
    ttl: int,
    clock: Clock,
) -> PurposeProposalStore:
    return CachedPurposeProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeProposalQuery:
    """Selects purpose proposals. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeProposal]) -> list[PurposeProposal]:
        matched: list[PurposeProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_proposals(store: PurposeProposalStore, query: PurposeProposalQuery) -> list[PurposeProposal]:
    return query.apply(store.list())


class PurposeProposalAdjuster(Protocol):
    """One step of the purpose proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeProposal, value: float) -> float: ...


@dataclass
class CapPurposeProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPurposeProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPurposeProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PurposeProposalEngine:
    """Runs the purpose proposal steps in order and keeps a trace of each."""

    steps: list[PurposeProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_proposal_engine() -> PurposeProposalEngine:
    return PurposeProposalEngine(
        steps=[CapPurposeProposalAdjuster(cap=21365.0), MinimumPurposeProposalAdjuster(minimum=41.0), TieredPurposeProposalAdjuster(bounds=[3613.0, 7150.0], rates=[1.01, 0.87])],
        trace=[],
        floor=0.2,
        ceiling=5843.5,
    )


@dataclass
class PurposeProposalReport:
    """Totals of purpose proposals by label."""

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


def build_purpose_proposal_report(title: str, items: list[PurposeProposal], clock: Clock) -> PurposeProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PurposeProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeProposalWorkflow:
    """Moves purpose proposals through their life cycle and keeps a journal of what it did."""

    store: PurposeProposalStore
    validator: PurposeProposalValidator
    clock: Clock
    journal: list[str]
    engine: PurposeProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose proposal {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_purpose_proposal_workflow(store: PurposeProposalStore, clock: Clock) -> PurposeProposalWorkflow:
    return PurposeProposalWorkflow(
        store=store,
        validator=default_purpose_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_proposal_engine(),
    )


def purpose_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_purpose_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_purpose_proposal(score: float) -> str:
    """Names the band a purpose proposal score falls in."""
    if score < 6.9:
        return "low"
    if score < 9.8:
        return "elevated"
    if score < 70.5:
        return "minimal"
    if score < 73.8:
        return "ok"
    return "high"
