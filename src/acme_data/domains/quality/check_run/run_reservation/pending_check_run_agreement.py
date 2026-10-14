"""Pending check run agreements: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.threshold.lenient_expectation_threshold import (
    classify_lenient_expectation_threshold,
)
from acme_data.domains.quality.expectation.threshold.tiered_expectation_review import TieredExpectationReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingCheckRunAgreementStatus(StrEnum):
    """Where a pending check run agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCheckRunAgreement:
    """A pending check run agreement. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    minimum: float
    currency: str
    status: PendingCheckRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunAgreementStatus) -> bool:
        match self.status:
            case PendingCheckRunAgreementStatus.PROPOSED:
                match next_:
                    case PendingCheckRunAgreementStatus.APPROVED:
                        return True
                return False
            case PendingCheckRunAgreementStatus.APPROVED:
                return next_ == PendingCheckRunAgreementStatus.REJECTED
            case PendingCheckRunAgreementStatus.REJECTED:
                match next_:
                    case PendingCheckRunAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCheckRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending check run agreement'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.floor_value * self.minimum, 2)

    def copy(self) -> PendingCheckRunAgreement:
        return PendingCheckRunAgreement(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            minimum=self.minimum,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_check_run_agreement(code: str, title: str) -> PendingCheckRunAgreement:
    """Starts a pending check run agreement in status proposed."""
    return PendingCheckRunAgreement(
        code=code,
        title=title,
        floor_value=0.0,
        minimum=0.0,
        currency="",
        status=PendingCheckRunAgreementStatus.PROPOSED,
    )


class PendingCheckRunAgreementRule(Protocol):
    """A rule a pending check run agreement must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunAgreement) -> list[str]: ...


@dataclass
class PendingCheckRunAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PendingCheckRunAgreement) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PendingCheckRunAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingCheckRunAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PendingCheckRunAgreementTitleLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunAgreementValidator:
    """Runs every rule of a pending check run agreement."""

    rules: list[PendingCheckRunAgreementRule]

    def validate(self, item: PendingCheckRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCheckRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_agreement_validator() -> PendingCheckRunAgreementValidator:
    return PendingCheckRunAgreementValidator(
        rules=[PendingCheckRunAgreementMinimumRangeRule(min=3.2, max=2035.8), PendingCheckRunAgreementAllowedCodeRule(allowed=[]), PendingCheckRunAgreementTitleLengthRule(max_length=1000)],
    )


class PendingCheckRunAgreementStore(Protocol):
    """Keeps pending check run agreements by code."""

    def find(self, code: str) -> PendingCheckRunAgreement | None: ...

    def save(self, item: PendingCheckRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCheckRunAgreement]: ...


@dataclass
class MemoryPendingCheckRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCheckRunAgreement]
    order: list[str]

    def find(self, code: str) -> PendingCheckRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCheckRunAgreement) -> None:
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

    def list(self) -> list[PendingCheckRunAgreement]:
        out: list[PendingCheckRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_check_run_agreement_store() -> PendingCheckRunAgreementStore:
    return MemoryPendingCheckRunAgreementStore(items={}, order=[])


@dataclass
class CachedPendingCheckRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCheckRunAgreementStore
    entries: dict[str, PendingCheckRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCheckRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCheckRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCheckRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCheckRunAgreement]:
        return self.inner.list()


def new_cached_pending_check_run_agreement_store(
    inner: MemoryPendingCheckRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> PendingCheckRunAgreementStore:
    return CachedPendingCheckRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCheckRunAgreementQuery:
    """Selects pending check run agreements. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCheckRunAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCheckRunAgreement]) -> list[PendingCheckRunAgreement]:
        matched: list[PendingCheckRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_check_run_agreements(
    store: PendingCheckRunAgreementStore,
    query: PendingCheckRunAgreementQuery,
) -> list[PendingCheckRunAgreement]:
    return query.apply(store.list())


class PendingCheckRunAgreementModifier(Protocol):
    """One step of the pending check run agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCheckRunAgreement, value: float) -> float: ...


@dataclass
class FlaggedPendingCheckRunAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCheckRunAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingCheckRunAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingCheckRunAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingCheckRunAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCheckRunAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingCheckRunAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingCheckRunAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCheckRunAgreementEngine:
    """Runs the pending check run agreement steps in order and keeps a trace of each."""

    steps: list[PendingCheckRunAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingCheckRunAgreement) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCheckRunAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_check_run_agreement_engine(flags: Registry) -> PendingCheckRunAgreementEngine:
    return PendingCheckRunAgreementEngine(
        steps=[FlaggedPendingCheckRunAgreementAdjuster(flags=flags, flag="pending-check-run-agreement-global", percent=-4.1), CapPendingCheckRunAgreementAdjuster(cap=47473.0), TieredPendingCheckRunAgreementAdjuster(bounds=[1480.0, 6278.0, 6330.0, 6581.0], rates=[1.02, 0.85, 0.86, 1.11]), PercentPendingCheckRunAgreementAdjuster(percent=-14.7)],
        trace=[],
        floor=1.0,
        ceiling=41339.2,
    )


@dataclass
class PendingCheckRunAgreementView:
    """How screens and exports show a pending check run agreement."""

    code: str
    title: str
    floor_value_text: str
    minimum_text: str
    currency: str
    status_label: str


def to_pending_check_run_agreement_view(item: PendingCheckRunAgreement) -> PendingCheckRunAgreementView:
    return PendingCheckRunAgreementView(
        code=item.code,
        title=truncate(item.title, 40),
        floor_value_text=format(item.floor_value, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_pending_check_run_agreement_views(
    items: list[PendingCheckRunAgreement],
) -> list[PendingCheckRunAgreementView]:
    views: list[PendingCheckRunAgreementView] = []
    for item in items:
        views.append(to_pending_check_run_agreement_view(item))
    return views


def sum_pending_check_run_agreement_view(view: PendingCheckRunAgreementView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_minimum = float(view.minimum_text)
    return parsed_floor_value + parsed_minimum


@dataclass
class PendingCheckRunAgreementDesk:
    """Moves pending check run agreements through their life cycle and keeps a journal of what it did."""

    store: PendingCheckRunAgreementStore
    validator: PendingCheckRunAgreementValidator
    clock: Clock
    journal: list[str]
    engine: PendingCheckRunAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCheckRunAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCheckRunAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run agreement {code} not found")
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


def new_pending_check_run_agreement_desk(
    store: PendingCheckRunAgreementStore,
    clock: Clock,
    flags: Registry,
) -> PendingCheckRunAgreementDesk:
    return PendingCheckRunAgreementDesk(
        store=store,
        validator=default_pending_check_run_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_check_run_agreement_engine(flags),
    )


def pending_check_run_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_check_run_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_check_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_tiered_expectation_reviews_for_agreement(items: list[TieredExpectationReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_pending_check_run_agreements_from_review(
    items: list[TieredExpectationReview],
) -> list[PendingCheckRunAgreement]:
    out: list[PendingCheckRunAgreement] = []
    for item in items:
        derived = new_pending_check_run_agreement(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_pending_check_run_agreement(item: PendingCheckRunAgreement) -> str:
    return classify_lenient_expectation_threshold(item.adjusted_volume())
