"""Quarantine proposals: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineProposalStatus(StrEnum):
    """Where a quarantine proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantineProposal:
    """One quarantine proposal, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    budget: float
    archived: bool
    locale: str
    status: QuarantineProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantineProposalStatus) -> bool:
        match self.status:
            case QuarantineProposalStatus.PROPOSED:
                match next_:
                    case QuarantineProposalStatus.REJECTED:
                        return True
                return False
            case QuarantineProposalStatus.APPROVED:
                match next_:
                    case QuarantineProposalStatus.REJECTED | QuarantineProposalStatus.WITHDRAWN:
                        return True
                return False
            case QuarantineProposalStatus.REJECTED:
                return next_ == QuarantineProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: QuarantineProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> QuarantineProposal:
        return QuarantineProposal(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            budget=self.budget,
            archived=self.archived,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_quarantine_proposal(code: str, title: str) -> QuarantineProposal:
    """Starts a quarantine proposal in status proposed."""
    return QuarantineProposal(
        code=code,
        title=title,
        external_ref="",
        budget=0.0,
        archived=False,
        locale="",
        status=QuarantineProposalStatus.PROPOSED,
    )


class QuarantineProposalRule(Protocol):
    """A rule a quarantine proposal must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineProposal) -> list[str]: ...


@dataclass
class QuarantineProposalBudgetRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineProposal) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineProposalLocaleLengthRule:
    max_length: int

    def check(self, item: QuarantineProposal) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineProposalRequiredCodeRule:
    message: str

    def check(self, item: QuarantineProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineProposalTitleLengthRule:
    max_length: int

    def check(self, item: QuarantineProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineProposalRequiredLocaleRule:
    message: str

    def check(self, item: QuarantineProposal) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineProposalValidator:
    """Runs every rule of a quarantine proposal."""

    rules: list[QuarantineProposalRule]

    def validate(self, item: QuarantineProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_proposal_validator() -> QuarantineProposalValidator:
    return QuarantineProposalValidator(
        rules=[QuarantineProposalBudgetRangeRule(min=5.9, max=3106.9), QuarantineProposalLocaleLengthRule(max_length=86400), QuarantineProposalRequiredCodeRule(message="quarantine proposal needs an entry"), QuarantineProposalTitleLengthRule(max_length=64), QuarantineProposalRequiredLocaleRule(message="quarantine proposal needs a value")],
    )


class QuarantineProposalStore(Protocol):
    """Keeps quarantine proposals by code."""

    def find(self, code: str) -> QuarantineProposal | None: ...

    def save(self, item: QuarantineProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineProposal]: ...


@dataclass
class MemoryQuarantineProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineProposal]
    order: list[str]

    def find(self, code: str) -> QuarantineProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineProposal) -> None:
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

    def list(self) -> list[QuarantineProposal]:
        out: list[QuarantineProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_proposal_store() -> QuarantineProposalStore:
    return MemoryQuarantineProposalStore(items={}, order=[])


@dataclass
class CachedQuarantineProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineProposalStore
    entries: dict[str, QuarantineProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineProposal]:
        return self.inner.list()


def new_cached_quarantine_proposal_store(
    inner: MemoryQuarantineProposalStore,
    ttl: int,
    clock: Clock,
) -> QuarantineProposalStore:
    return CachedQuarantineProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineProposalQuery:
    """Selects quarantine proposals. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineProposal) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineProposal]) -> list[QuarantineProposal]:
        matched: list[QuarantineProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_proposals(
    store: QuarantineProposalStore,
    query: QuarantineProposalQuery,
) -> list[QuarantineProposal]:
    return query.apply(store.list())


class QuarantineProposalStep(Protocol):
    """One step of the quarantine proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineProposal, value: float) -> float: ...


@dataclass
class LocaleQuarantineProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: QuarantineProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QuarantineProposalBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: QuarantineProposal, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PercentQuarantineProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQuarantineProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQuarantineProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumQuarantineProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QuarantineProposalEngine:
    """Runs the quarantine proposal steps in order and keeps a trace of each."""

    steps: list[QuarantineProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QuarantineProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_quarantine_proposal_engine(flags: Registry) -> QuarantineProposalEngine:
    return QuarantineProposalEngine(
        steps=[LocaleQuarantineProposalAdjuster(factors={"central": 1.38, "retail": 1.33}), QuarantineProposalBudgetOffsetAdjuster(weight=0.98), PercentQuarantineProposalAdjuster(percent=9.2), FlaggedQuarantineProposalAdjuster(flags=flags, flag="quarantine-proposal-capped", percent=-9.1), TieredQuarantineProposalAdjuster(bounds=[2540.0, 3213.0, 3927.0], rates=[0.87, 0.99, 1.08]), MinimumQuarantineProposalAdjuster(minimum=25.3)],
        trace=[],
        floor=1.7,
        ceiling=38640.7,
    )


@dataclass
class QuarantineProposalView:
    """How screens and exports show a quarantine proposal."""

    code: str
    title: str
    external_ref_text: str
    budget_text: str
    archived: str
    locale_text: str
    status_label: str


def to_quarantine_proposal_view(item: QuarantineProposal) -> QuarantineProposalView:
    return QuarantineProposalView(
        code=item.code,
        title=item.title,
        external_ref_text=truncate(item.external_ref, 120),
        budget_text=format(item.budget, ".2f"),
        archived=f"{item.archived}",
        locale_text=truncate(item.locale, 120),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_proposal_views(items: list[QuarantineProposal]) -> list[QuarantineProposalView]:
    views: list[QuarantineProposalView] = []
    for item in items:
        views.append(to_quarantine_proposal_view(item))
    return views


def sum_quarantine_proposal_view(view: QuarantineProposalView) -> float:
    parsed_budget = float(view.budget_text)
    return parsed_budget


@dataclass
class QuarantineProposalReport:
    """Totals of quarantine proposals by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_quarantine_proposal_report(
    title: str,
    items: list[QuarantineProposal],
    clock: Clock,
) -> QuarantineProposalReport:
    groups: dict[str, list[QuarantineProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return QuarantineProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineProposalCoordinator:
    """Moves quarantine proposals through their life cycle and keeps a journal of what it did."""

    store: QuarantineProposalStore
    validator: QuarantineProposalValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine proposal {code} not found")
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


def new_quarantine_proposal_coordinator(
    store: QuarantineProposalStore,
    clock: Clock,
    flags: Registry,
) -> QuarantineProposalCoordinator:
    return QuarantineProposalCoordinator(
        store=store,
        validator=default_quarantine_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_proposal_engine(flags),
    )


def quarantine_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22111.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22111.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_quarantine_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
