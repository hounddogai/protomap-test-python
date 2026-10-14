"""Primary cursor proposals: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.record_item.manual_backfill_agreement import (
    ManualBackfillAgreement,
    normalize_manual_backfill_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryCursorProposalStatus(StrEnum):
    """Where a primary cursor proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryCursorProposal:
    """One primary cursor proposal, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    retries: int
    discount: float
    column: str
    minimum: float
    unit: str
    duration_minutes: int
    status: PrimaryCursorProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCursorProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCursorProposalStatus) -> bool:
        match self.status:
            case PrimaryCursorProposalStatus.CREATED:
                match next_:
                    case PrimaryCursorProposalStatus.VALIDATED | PrimaryCursorProposalStatus.RETIRED:
                        return True
                return False
            case PrimaryCursorProposalStatus.VALIDATED:
                match next_:
                    case PrimaryCursorProposalStatus.PUBLISHED:
                        return True
                return False
            case PrimaryCursorProposalStatus.PUBLISHED:
                return next_ == PrimaryCursorProposalStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryCursorProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cursor proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary cursor proposal'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.retries), 2)

    def copy(self) -> PrimaryCursorProposal:
        return PrimaryCursorProposal(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            retries=self.retries,
            discount=self.discount,
            column=self.column,
            minimum=self.minimum,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_cursor_proposal(code: str, name: str) -> PrimaryCursorProposal:
    """Starts a primary cursor proposal in status created."""
    return PrimaryCursorProposal(
        code=code,
        name=name,
        pinned=False,
        retries=0,
        discount=0.0,
        column="",
        minimum=0.0,
        unit="",
        duration_minutes=0,
        status=PrimaryCursorProposalStatus.CREATED,
    )


class PrimaryCursorProposalRule(Protocol):
    """A rule a primary cursor proposal must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCursorProposal) -> list[str]: ...


@dataclass
class PrimaryCursorProposalColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorProposal) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCursorProposal) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorProposalPinnedGuardRule:
    limit: int

    def check(self, item: PrimaryCursorProposal) -> list[str]:
        if item.pinned and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PrimaryCursorProposalUnitLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorProposal) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorProposalNameLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorProposalValidator:
    """Runs every rule of a primary cursor proposal."""

    rules: list[PrimaryCursorProposalRule]

    def validate(self, item: PrimaryCursorProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCursorProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCursorProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cursor_proposal_validator() -> PrimaryCursorProposalValidator:
    return PrimaryCursorProposalValidator(
        rules=[PrimaryCursorProposalColumnLengthRule(max_length=86400), PrimaryCursorProposalRetriesRangeRule(min=255, max=1000), PrimaryCursorProposalPinnedGuardRule(limit=1000), PrimaryCursorProposalUnitLengthRule(max_length=86400), PrimaryCursorProposalNameLengthRule(max_length=255)],
    )


class PrimaryCursorProposalStore(Protocol):
    """Keeps primary cursor proposals by code."""

    def find(self, code: str) -> PrimaryCursorProposal | None: ...

    def save(self, item: PrimaryCursorProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCursorProposal]: ...


@dataclass
class MemoryPrimaryCursorProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCursorProposal]
    order: list[str]

    def find(self, code: str) -> PrimaryCursorProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCursorProposal) -> None:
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

    def list(self) -> list[PrimaryCursorProposal]:
        out: list[PrimaryCursorProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cursor_proposal_store() -> PrimaryCursorProposalStore:
    return MemoryPrimaryCursorProposalStore(items={}, order=[])


@dataclass
class CachedPrimaryCursorProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCursorProposalStore
    entries: dict[str, PrimaryCursorProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCursorProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCursorProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCursorProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCursorProposal]:
        return self.inner.list()


def new_cached_primary_cursor_proposal_store(
    inner: MemoryPrimaryCursorProposalStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCursorProposalStore:
    return CachedPrimaryCursorProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCursorProposalQuery:
    """Selects primary cursor proposals. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCursorProposal) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCursorProposal]) -> list[PrimaryCursorProposal]:
        matched: list[PrimaryCursorProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cursor_proposals(
    store: PrimaryCursorProposalStore,
    query: PrimaryCursorProposalQuery,
) -> list[PrimaryCursorProposal]:
    return query.apply(store.list())


class PrimaryCursorProposalModifier(Protocol):
    """One step of the primary cursor proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCursorProposal, value: float) -> float: ...


@dataclass
class CapPrimaryCursorProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCursorProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPrimaryCursorProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCursorProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryCursorProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCursorProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryCursorProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCursorProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryCursorProposalEngine:
    """Runs the primary cursor proposal steps in order and keeps a trace of each."""

    steps: list[PrimaryCursorProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryCursorProposal) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryCursorProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_cursor_proposal_engine() -> PrimaryCursorProposalEngine:
    return PrimaryCursorProposalEngine(
        steps=[CapPrimaryCursorProposalAdjuster(cap=3181.0), PercentPrimaryCursorProposalAdjuster(percent=-21.0), MinimumPrimaryCursorProposalAdjuster(minimum=5.7), TieredPrimaryCursorProposalAdjuster(bounds=[1280.0, 1686.0, 3230.0], rates=[1.13, 0.9, 0.83])],
        trace=[],
        floor=2.0,
        ceiling=47425.7,
    )


@dataclass
class PrimaryCursorProposalView:
    """How screens and exports show a primary cursor proposal."""

    code: str
    name: str
    pinned_text: str
    retries: str
    discount: str
    column: str
    minimum_text: str
    unit: str
    duration_minutes: str
    status_label: str


def to_primary_cursor_proposal_view(item: PrimaryCursorProposal) -> PrimaryCursorProposalView:
    return PrimaryCursorProposalView(
        code=truncate(item.code, 80),
        name=item.name,
        pinned_text=f"{item.pinned}",
        retries=str(item.retries),
        discount=format(item.discount, ".2f"),
        column=item.column,
        minimum_text=format(item.minimum, ".2f"),
        unit=item.unit,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_primary_cursor_proposal_views(items: list[PrimaryCursorProposal]) -> list[PrimaryCursorProposalView]:
    views: list[PrimaryCursorProposalView] = []
    for item in items:
        views.append(to_primary_cursor_proposal_view(item))
    return views


def sum_primary_cursor_proposal_view(view: PrimaryCursorProposalView) -> float:
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_retries) + parsed_discount + parsed_minimum


@dataclass
class PrimaryCursorProposalService:
    """Moves primary cursor proposals through their life cycle and keeps a journal of what it did."""

    store: PrimaryCursorProposalStore
    validator: PrimaryCursorProposalValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryCursorProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCursorProposalStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCursorProposalStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor proposal {code} not found")
        result = self.engine.price(item)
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


def new_primary_cursor_proposal_service(
    store: PrimaryCursorProposalStore,
    clock: Clock,
) -> PrimaryCursorProposalService:
    return PrimaryCursorProposalService(
        store=store,
        validator=default_primary_cursor_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_cursor_proposal_engine(),
    )


def primary_cursor_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_cursor_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-cursor-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_backfill_agreements_for_proposal(items: list[ManualBackfillAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_primary_cursor_proposals_from_agreement(
    items: list[ManualBackfillAgreement],
) -> list[PrimaryCursorProposal]:
    out: list[PrimaryCursorProposal] = []
    for item in items:
        derived = new_primary_cursor_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_primary_cursor_proposal(item: PrimaryCursorProposal) -> str:
    return normalize_manual_backfill_agreement_code(item.code)
