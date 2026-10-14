"""Expectation proposals: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.cycle.capped_profile_cycle import capped_profile_cycle_weight
from acme_data.domains.quality.profile.cycle.profile_checkpoint import ProfileCheckpoint
from acme_data.domains.quality.quarantine.proposal.quarantine_request import (
    QuarantineRequest,
    quarantine_request_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationProposalStatus(StrEnum):
    """Where a expectation proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExpectationProposal:
    """A expectation proposal. Its code is unique within a tenant."""

    code: str
    title: str
    margin: float
    external_ref: str
    amount: float
    status: ExpectationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExpectationProposalStatus) -> bool:
        match self.status:
            case ExpectationProposalStatus.DRAFT:
                return next_ == ExpectationProposalStatus.CLOSED
            case ExpectationProposalStatus.PENDING:
                match next_:
                    case ExpectationProposalStatus.ACTIVE:
                        return True
                return False
            case ExpectationProposalStatus.ACTIVE:
                match next_:
                    case ExpectationProposalStatus.CLOSED:
                        return True
                return False
            case ExpectationProposalStatus.SUSPENDED:
                return next_ == ExpectationProposalStatus.CLOSED
        return False

    def move_to(self, next_: ExpectationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(self.amount * self.margin, 2)

    def copy(self) -> ExpectationProposal:
        return ExpectationProposal(
            code=self.code,
            title=self.title,
            margin=self.margin,
            external_ref=self.external_ref,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_expectation_proposal(code: str, title: str) -> ExpectationProposal:
    """Starts a expectation proposal in status draft."""
    return ExpectationProposal(
        code=code,
        title=title,
        margin=0.0,
        external_ref="",
        amount=0.0,
        status=ExpectationProposalStatus.DRAFT,
    )


class ExpectationProposalRule(Protocol):
    """A rule a expectation proposal must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationProposal) -> list[str]: ...


@dataclass
class ExpectationProposalAmountRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationProposal) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationProposalMarginRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationProposal) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ExpectationProposalTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationProposalCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationProposalValidator:
    """Runs every rule of a expectation proposal."""

    rules: list[ExpectationProposalRule]

    def validate(self, item: ExpectationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_proposal_validator() -> ExpectationProposalValidator:
    return ExpectationProposalValidator(
        rules=[ExpectationProposalAmountRangeRule(min=4.1, max=4616.1), ExpectationProposalMarginRangeRule(min=9.5, max=1096.5), ExpectationProposalTitleLengthRule(max_length=16), ExpectationProposalCodeLengthRule(max_length=255)],
    )


class ExpectationProposalStore(Protocol):
    """Keeps expectation proposals by code."""

    def find(self, code: str) -> ExpectationProposal | None: ...

    def save(self, item: ExpectationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationProposal]: ...


@dataclass
class MemoryExpectationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationProposal]
    order: list[str]

    def find(self, code: str) -> ExpectationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationProposal) -> None:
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

    def list(self) -> list[ExpectationProposal]:
        out: list[ExpectationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_proposal_store() -> ExpectationProposalStore:
    return MemoryExpectationProposalStore(items={}, order=[])


@dataclass
class CachedExpectationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationProposalStore
    entries: dict[str, ExpectationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationProposal]:
        return self.inner.list()


def new_cached_expectation_proposal_store(
    inner: MemoryExpectationProposalStore,
    ttl: int,
    clock: Clock,
) -> ExpectationProposalStore:
    return CachedExpectationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationProposalQuery:
    """Selects expectation proposals. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationProposal]) -> list[ExpectationProposal]:
        matched: list[ExpectationProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_proposals(
    store: ExpectationProposalStore,
    query: ExpectationProposalQuery,
) -> list[ExpectationProposal]:
    return query.apply(store.list())


class ExpectationProposalModifier(Protocol):
    """One step of the expectation proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationProposal, value: float) -> float: ...


@dataclass
class FlaggedExpectationProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentExpectationProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleExpectationProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExpectationProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExpectationProposalMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ExpectationProposal, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class ExpectationProposalEngine:
    """Runs the expectation proposal steps in order and keeps a trace of each."""

    steps: list[ExpectationProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExpectationProposal) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_expectation_proposal_engine(flags: Registry) -> ExpectationProposalEngine:
    return ExpectationProposalEngine(
        steps=[FlaggedExpectationProposalAdjuster(flags=flags, flag="expectation-proposal-regional", percent=-6.0), MinimumExpectationProposalAdjuster(minimum=33.6), PercentExpectationProposalAdjuster(percent=-21.9), TitleExpectationProposalAdjuster(factors={"online": 0.96, "retail": 1.15}), ExpectationProposalMarginOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=2.4,
        ceiling=59010.8,
    )


@dataclass
class ExpectationProposalView:
    """How screens and exports show a expectation proposal."""

    code_text: str
    title: str
    margin: str
    external_ref_text: str
    amount: str
    status_label: str


def to_expectation_proposal_view(item: ExpectationProposal) -> ExpectationProposalView:
    return ExpectationProposalView(
        code_text=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        external_ref_text=item.external_ref,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_proposal_views(items: list[ExpectationProposal]) -> list[ExpectationProposalView]:
    views: list[ExpectationProposalView] = []
    for item in items:
        views.append(to_expectation_proposal_view(item))
    return views


def sum_expectation_proposal_view(view: ExpectationProposalView) -> float:
    parsed_margin = float(view.margin)
    parsed_amount = float(view.amount)
    return parsed_margin + parsed_amount


@dataclass
class ExpectationProposalReport:
    """Totals of expectation proposals by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_expectation_proposal_report(
    title: str,
    items: list[ExpectationProposal],
    clock: Clock,
) -> ExpectationProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationProposalCoordinator:
    """Moves expectation proposals through their life cycle and keeps a journal of what it did."""

    store: ExpectationProposalStore
    validator: ExpectationProposalValidator
    clock: Clock
    journal: list[str]
    engine: ExpectationProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationProposalStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationProposalStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation proposal {code} not found")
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


def new_expectation_proposal_coordinator(
    store: ExpectationProposalStore,
    clock: Clock,
    flags: Registry,
) -> ExpectationProposalCoordinator:
    return ExpectationProposalCoordinator(
        store=store,
        validator=default_expectation_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_expectation_proposal_engine(flags),
    )


def expectation_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def expectation_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83364.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83364.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_profile_checkpoints_for_proposal(items: list[ProfileCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_expectation_proposals_from_checkpoint(items: list[ProfileCheckpoint]) -> list[ExpectationProposal]:
    out: list[ExpectationProposal] = []
    for item in items:
        derived = new_expectation_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_expectation_proposal(item: ExpectationProposal) -> float:
    return capped_profile_cycle_weight(1, True)


def summarize_quarantine_requests_for_proposal(items: list[QuarantineRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_expectation_proposals_from_request(items: list[QuarantineRequest]) -> list[ExpectationProposal]:
    out: list[ExpectationProposal] = []
    for item in items:
        derived = new_expectation_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_expectation_proposal(item: ExpectationProposal) -> str:
    return quarantine_request_bucket(item.weighted_load())
