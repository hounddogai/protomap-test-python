"""Regional guardrail proposals: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.summary.adaptive_guardrail_draft import AdaptiveGuardrailDraft
from acme_data.domains.experimentation.guardrail.summary.strict_guardrail_summary import (
    normalize_strict_guardrail_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalGuardrailProposalStatus(StrEnum):
    """Where a regional guardrail proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalGuardrailProposal:
    """The record of a regional guardrail proposal and its current status."""

    code: str
    label: str
    threshold: float
    segment: str
    expires_at: int
    null_ratio: float
    window_days: int
    priority: int
    quantity: int
    weight: float
    active: bool
    status: RegionalGuardrailProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGuardrailProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalGuardrailProposalStatus) -> bool:
        match self.status:
            case RegionalGuardrailProposalStatus.DRAFT:
                match next_:
                    case RegionalGuardrailProposalStatus.SUSPENDED:
                        return True
                return False
            case RegionalGuardrailProposalStatus.PENDING:
                return next_ == RegionalGuardrailProposalStatus.ACTIVE or next_ == RegionalGuardrailProposalStatus.SUSPENDED
            case RegionalGuardrailProposalStatus.ACTIVE:
                match next_:
                    case RegionalGuardrailProposalStatus.CLOSED:
                        return True
                return False
            case RegionalGuardrailProposalStatus.SUSPENDED:
                return next_ == RegionalGuardrailProposalStatus.CLOSED
        return False

    def move_to(self, next_: RegionalGuardrailProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional guardrail proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.priority) * self.weight, 2)

    def copy(self) -> RegionalGuardrailProposal:
        return RegionalGuardrailProposal(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            segment=self.segment,
            expires_at=self.expires_at,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            priority=self.priority,
            quantity=self.quantity,
            weight=self.weight,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_guardrail_proposal(code: str, label: str) -> RegionalGuardrailProposal:
    """Starts a regional guardrail proposal in status draft."""
    return RegionalGuardrailProposal(
        code=code,
        label=label,
        threshold=0.0,
        segment="",
        expires_at=0,
        null_ratio=0.0,
        window_days=0,
        priority=0,
        quantity=0,
        weight=0.0,
        active=False,
        status=RegionalGuardrailProposalStatus.DRAFT,
    )


class RegionalGuardrailProposalRule(Protocol):
    """A rule a regional guardrail proposal must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGuardrailProposal) -> list[str]: ...


@dataclass
class RegionalGuardrailProposalCodePrefixRule:
    prefix: str

    def check(self, item: RegionalGuardrailProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalGuardrailProposalRequiredCodeRule:
    message: str

    def check(self, item: RegionalGuardrailProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailProposalActiveGuardRule:
    limit: float

    def check(self, item: RegionalGuardrailProposal) -> list[str]:
        if item.active and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while active"]
        return []


@dataclass
class RegionalGuardrailProposalRequiredSegmentRule:
    message: str

    def check(self, item: RegionalGuardrailProposal) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailProposalValidator:
    """Runs every rule of a regional guardrail proposal."""

    rules: list[RegionalGuardrailProposalRule]

    def validate(self, item: RegionalGuardrailProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGuardrailProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGuardrailProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_guardrail_proposal_validator() -> RegionalGuardrailProposalValidator:
    return RegionalGuardrailProposalValidator(
        rules=[RegionalGuardrailProposalCodePrefixRule(prefix="Q"), RegionalGuardrailProposalRequiredCodeRule(message="regional guardrail proposal needs an entry"), RegionalGuardrailProposalActiveGuardRule(limit=4.5), RegionalGuardrailProposalRequiredSegmentRule(message="regional guardrail proposal needs an entry")],
    )


class RegionalGuardrailProposalStore(Protocol):
    """Keeps regional guardrail proposals by code."""

    def find(self, code: str) -> RegionalGuardrailProposal | None: ...

    def save(self, item: RegionalGuardrailProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGuardrailProposal]: ...


@dataclass
class MemoryRegionalGuardrailProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGuardrailProposal]
    order: list[str]

    def find(self, code: str) -> RegionalGuardrailProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGuardrailProposal) -> None:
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

    def list(self) -> list[RegionalGuardrailProposal]:
        out: list[RegionalGuardrailProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_guardrail_proposal_store() -> RegionalGuardrailProposalStore:
    return MemoryRegionalGuardrailProposalStore(items={}, order=[])


@dataclass
class CachedRegionalGuardrailProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGuardrailProposalStore
    entries: dict[str, RegionalGuardrailProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGuardrailProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGuardrailProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGuardrailProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGuardrailProposal]:
        return self.inner.list()


def new_cached_regional_guardrail_proposal_store(
    inner: MemoryRegionalGuardrailProposalStore,
    ttl: int,
    clock: Clock,
) -> RegionalGuardrailProposalStore:
    return CachedRegionalGuardrailProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGuardrailProposalQuery:
    """Selects regional guardrail proposals. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGuardrailProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGuardrailProposal]) -> list[RegionalGuardrailProposal]:
        matched: list[RegionalGuardrailProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_guardrail_proposals(
    store: RegionalGuardrailProposalStore,
    query: RegionalGuardrailProposalQuery,
) -> list[RegionalGuardrailProposal]:
    return query.apply(store.list())


class RegionalGuardrailProposalFactor(Protocol):
    """One step of the regional guardrail proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGuardrailProposal, value: float) -> float: ...


@dataclass
class MinimumRegionalGuardrailProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGuardrailProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalGuardrailProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalGuardrailProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalGuardrailProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalGuardrailProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalGuardrailProposalEngine:
    """Runs the regional guardrail proposal steps in order and keeps a trace of each."""

    steps: list[RegionalGuardrailProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalGuardrailProposal) -> float:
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

    def evaluate_all(self, items: list[RegionalGuardrailProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_guardrail_proposal_engine() -> RegionalGuardrailProposalEngine:
    return RegionalGuardrailProposalEngine(
        steps=[MinimumRegionalGuardrailProposalAdjuster(minimum=19.5), PercentRegionalGuardrailProposalAdjuster(percent=-13.4), RoundingRegionalGuardrailProposalAdjuster(step=5.0)],
        trace=[],
        floor=1.9,
        ceiling=85860.3,
    )


@dataclass
class RegionalGuardrailProposalManager:
    """Moves regional guardrail proposals through their life cycle and keeps a journal of what it did."""

    store: RegionalGuardrailProposalStore
    validator: RegionalGuardrailProposalValidator
    clock: Clock
    journal: list[str]
    engine: RegionalGuardrailProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalGuardrailProposalStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalGuardrailProposalStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional guardrail proposal {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_guardrail_proposal_manager(
    store: RegionalGuardrailProposalStore,
    clock: Clock,
) -> RegionalGuardrailProposalManager:
    return RegionalGuardrailProposalManager(
        store=store,
        validator=default_regional_guardrail_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_guardrail_proposal_engine(),
    )


def regional_guardrail_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def regional_guardrail_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75057.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75057.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_guardrail_proposal_code(code: str) -> str:
    """Puts a regional guardrail proposal code in its canonical RGP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGP-"):
        return clean
    return f"RGP-{clean.replace(' ', '-')}"


def regional_guardrail_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_adaptive_guardrail_drafts_for_proposal(items: list[AdaptiveGuardrailDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_regional_guardrail_proposals_from_draft(
    items: list[AdaptiveGuardrailDraft],
) -> list[RegionalGuardrailProposal]:
    out: list[RegionalGuardrailProposal] = []
    for item in items:
        derived = new_regional_guardrail_proposal(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_regional_guardrail_proposal(item: RegionalGuardrailProposal) -> str:
    return normalize_strict_guardrail_summary_code(item.code)
