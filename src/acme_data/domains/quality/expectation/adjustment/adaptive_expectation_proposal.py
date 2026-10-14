"""Adaptive expectation proposals: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.quota.tiered_expectation_audit import (
    TieredExpectationAudit,
    normalize_tiered_expectation_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveExpectationProposalStatus(StrEnum):
    """Where a adaptive expectation proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveExpectationProposal:
    """The record of a adaptive expectation proposal and its current status."""

    code: str
    title: str
    external_ref: str
    score: float
    summary: str
    grace_days: int
    status: AdaptiveExpectationProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExpectationProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExpectationProposalStatus) -> bool:
        match self.status:
            case AdaptiveExpectationProposalStatus.REQUESTED:
                match next_:
                    case AdaptiveExpectationProposalStatus.GRANTED | AdaptiveExpectationProposalStatus.REVOKED:
                        return True
                return False
            case AdaptiveExpectationProposalStatus.GRANTED:
                return next_ == AdaptiveExpectationProposalStatus.REVOKED
            case AdaptiveExpectationProposalStatus.REVOKED:
                return next_ == AdaptiveExpectationProposalStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveExpectationProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive expectation proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive expectation proposal'} {self.code}"

    def net_value(self) -> float:
        return round(self.score - float(self.grace_days), 2)

    def copy(self) -> AdaptiveExpectationProposal:
        return AdaptiveExpectationProposal(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            score=self.score,
            summary=self.summary,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_expectation_proposal(code: str, title: str) -> AdaptiveExpectationProposal:
    """Starts a adaptive expectation proposal in status requested."""
    return AdaptiveExpectationProposal(
        code=code,
        title=title,
        external_ref="",
        score=0.0,
        summary="",
        grace_days=0,
        status=AdaptiveExpectationProposalStatus.REQUESTED,
    )


class AdaptiveExpectationProposalRule(Protocol):
    """A rule a adaptive expectation proposal must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExpectationProposal) -> list[str]: ...


@dataclass
class AdaptiveExpectationProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveExpectationProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class AdaptiveExpectationProposalCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExpectationProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExpectationProposalGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExpectationProposal) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExpectationProposalRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveExpectationProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationProposalRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveExpectationProposal) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationProposalValidator:
    """Runs every rule of a adaptive expectation proposal."""

    rules: list[AdaptiveExpectationProposalRule]

    def validate(self, item: AdaptiveExpectationProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveExpectationProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExpectationProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_expectation_proposal_validator() -> AdaptiveExpectationProposalValidator:
    return AdaptiveExpectationProposalValidator(
        rules=[AdaptiveExpectationProposalAllowedTitleRule(allowed=["regional"]), AdaptiveExpectationProposalCodeLengthRule(max_length=32), AdaptiveExpectationProposalGraceDaysRangeRule(min=32, max=32), AdaptiveExpectationProposalRequiredTitleRule(message="adaptive expectation proposal needs an entry"), AdaptiveExpectationProposalRequiredSummaryRule(message="adaptive expectation proposal needs an entry")],
    )


class AdaptiveExpectationProposalStore(Protocol):
    """Keeps adaptive expectation proposals by code."""

    def find(self, code: str) -> AdaptiveExpectationProposal | None: ...

    def save(self, item: AdaptiveExpectationProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExpectationProposal]: ...


@dataclass
class MemoryAdaptiveExpectationProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExpectationProposal]
    order: list[str]

    def find(self, code: str) -> AdaptiveExpectationProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExpectationProposal) -> None:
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

    def list(self) -> list[AdaptiveExpectationProposal]:
        out: list[AdaptiveExpectationProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_expectation_proposal_store() -> AdaptiveExpectationProposalStore:
    return MemoryAdaptiveExpectationProposalStore(items={}, order=[])


@dataclass
class CachedAdaptiveExpectationProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExpectationProposalStore
    entries: dict[str, AdaptiveExpectationProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExpectationProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExpectationProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExpectationProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExpectationProposal]:
        return self.inner.list()


def new_cached_adaptive_expectation_proposal_store(
    inner: MemoryAdaptiveExpectationProposalStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExpectationProposalStore:
    return CachedAdaptiveExpectationProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExpectationProposalQuery:
    """Selects adaptive expectation proposals. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExpectationProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExpectationProposal]) -> list[AdaptiveExpectationProposal]:
        matched: list[AdaptiveExpectationProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_expectation_proposals(
    store: AdaptiveExpectationProposalStore,
    query: AdaptiveExpectationProposalQuery,
) -> list[AdaptiveExpectationProposal]:
    return query.apply(store.list())


class AdaptiveExpectationProposalStep(Protocol):
    """One step of the adaptive expectation proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExpectationProposal, value: float) -> float: ...


@dataclass
class TieredAdaptiveExpectationProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExpectationProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveExpectationProposalGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: AdaptiveExpectationProposal, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingAdaptiveExpectationProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExpectationProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveExpectationProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExpectationProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveExpectationProposalEngine:
    """Runs the adaptive expectation proposal steps in order and keeps a trace of each."""

    steps: list[AdaptiveExpectationProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveExpectationProposal) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[AdaptiveExpectationProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_expectation_proposal_engine() -> AdaptiveExpectationProposalEngine:
    return AdaptiveExpectationProposalEngine(
        steps=[TieredAdaptiveExpectationProposalAdjuster(bounds=[7522.0, 8385.0], rates=[0.87, 1.13]), AdaptiveExpectationProposalGraceDaysOffsetAdjuster(weight=0.44), RoundingAdaptiveExpectationProposalAdjuster(step=0.25), CapAdaptiveExpectationProposalAdjuster(cap=6062.0)],
        trace=[],
        floor=0.4,
        ceiling=40493.2,
    )


@dataclass
class AdaptiveExpectationProposalView:
    """How screens and exports show a adaptive expectation proposal."""

    code_text: str
    title: str
    external_ref_text: str
    score: str
    summary: str
    grace_days: str
    status_label: str


def to_adaptive_expectation_proposal_view(item: AdaptiveExpectationProposal) -> AdaptiveExpectationProposalView:
    return AdaptiveExpectationProposalView(
        code_text=item.code,
        title=truncate(item.title, 64),
        external_ref_text=item.external_ref,
        score=format(item.score, ".2f"),
        summary=item.summary,
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_expectation_proposal_views(
    items: list[AdaptiveExpectationProposal],
) -> list[AdaptiveExpectationProposalView]:
    views: list[AdaptiveExpectationProposalView] = []
    for item in items:
        views.append(to_adaptive_expectation_proposal_view(item))
    return views


def sum_adaptive_expectation_proposal_view(view: AdaptiveExpectationProposalView) -> float:
    parsed_score = float(view.score)
    parsed_grace_days = int(view.grace_days)
    return parsed_score + float(parsed_grace_days)


@dataclass
class AdaptiveExpectationProposalManager:
    """Moves adaptive expectation proposals through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExpectationProposalStore
    validator: AdaptiveExpectationProposalValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExpectationProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExpectationProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExpectationProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation proposal {code} not found")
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


def new_adaptive_expectation_proposal_manager(
    store: AdaptiveExpectationProposalStore,
    clock: Clock,
) -> AdaptiveExpectationProposalManager:
    return AdaptiveExpectationProposalManager(
        store=store,
        validator=default_adaptive_expectation_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_expectation_proposal_engine(),
    )


def normalize_adaptive_expectation_proposal_code(code: str) -> str:
    """Puts a adaptive expectation proposal code in its canonical AEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AEP-"):
        return clean
    return f"AEP-{clean.replace(' ', '-')}"


def merge_adaptive_expectation_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_expectation_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56137.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56137.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_expectation_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_tiered_expectation_audits_for_proposal(items: list[TieredExpectationAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_adaptive_expectation_proposals_from_audit(
    items: list[TieredExpectationAudit],
) -> list[AdaptiveExpectationProposal]:
    out: list[AdaptiveExpectationProposal] = []
    for item in items:
        derived = new_adaptive_expectation_proposal(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_adaptive_expectation_proposal(item: AdaptiveExpectationProposal) -> str:
    return normalize_tiered_expectation_audit_code(item.code)
