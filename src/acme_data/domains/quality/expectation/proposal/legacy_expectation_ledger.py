"""Legacy expectation ledgers: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.agreement.adaptive_profile_allocation import AdaptiveProfileAllocation
from acme_data.domains.quality.profile.agreement.legacy_profile_summary import legacy_profile_summary_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class LegacyExpectationLedgerStatus(StrEnum):
    """Where a legacy expectation ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyExpectationLedger:
    """A legacy expectation ledger. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    feature_name: str
    category: str
    score: float
    status: LegacyExpectationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExpectationLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyExpectationLedgerStatus) -> bool:
        match self.status:
            case LegacyExpectationLedgerStatus.PLANNED:
                match next_:
                    case LegacyExpectationLedgerStatus.SCHEDULED | LegacyExpectationLedgerStatus.COMPLETED:
                        return True
                return False
            case LegacyExpectationLedgerStatus.SCHEDULED:
                return next_ == LegacyExpectationLedgerStatus.COMPLETED or next_ == LegacyExpectationLedgerStatus.CANCELLED
            case LegacyExpectationLedgerStatus.IN_PROGRESS:
                match next_:
                    case LegacyExpectationLedgerStatus.COMPLETED | LegacyExpectationLedgerStatus.CANCELLED:
                        return True
                return False
            case LegacyExpectationLedgerStatus.COMPLETED:
                match next_:
                    case LegacyExpectationLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExpectationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy expectation ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LegacyExpectationLedger:
        return LegacyExpectationLedger(
            code=self.code,
            title=self.title,
            country=self.country,
            feature_name=self.feature_name,
            category=self.category,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_expectation_ledger(code: str, title: str) -> LegacyExpectationLedger:
    """Starts a legacy expectation ledger in status planned."""
    return LegacyExpectationLedger(
        code=code,
        title=title,
        country="",
        feature_name="",
        category="",
        score=0.0,
        status=LegacyExpectationLedgerStatus.PLANNED,
    )


class LegacyExpectationLedgerRule(Protocol):
    """A rule a legacy expectation ledger must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExpectationLedger) -> list[str]: ...


@dataclass
class LegacyExpectationLedgerRequiredCountryRule:
    message: str

    def check(self, item: LegacyExpectationLedger) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExpectationLedgerCountryLengthRule:
    max_length: int

    def check(self, item: LegacyExpectationLedger) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExpectationLedgerCodeLengthRule:
    max_length: int

    def check(self, item: LegacyExpectationLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExpectationLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LegacyExpectationLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyExpectationLedgerAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyExpectationLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class LegacyExpectationLedgerTitleLengthRule:
    max_length: int

    def check(self, item: LegacyExpectationLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExpectationLedgerValidator:
    """Runs every rule of a legacy expectation ledger."""

    rules: list[LegacyExpectationLedgerRule]

    def validate(self, item: LegacyExpectationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExpectationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExpectationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_expectation_ledger_validator() -> LegacyExpectationLedgerValidator:
    return LegacyExpectationLedgerValidator(
        rules=[LegacyExpectationLedgerRequiredCountryRule(message="legacy expectation ledger needs a value"), LegacyExpectationLedgerCountryLengthRule(max_length=32), LegacyExpectationLedgerCodeLengthRule(max_length=80), LegacyExpectationLedgerCodePrefixRule(prefix="Q"), LegacyExpectationLedgerAllowedTitleRule(allowed=["default", "manual", "manual"]), LegacyExpectationLedgerTitleLengthRule(max_length=86400)],
    )


class LegacyExpectationLedgerStore(Protocol):
    """Keeps legacy expectation ledgers by code."""

    def find(self, code: str) -> LegacyExpectationLedger | None: ...

    def save(self, item: LegacyExpectationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExpectationLedger]: ...


@dataclass
class MemoryLegacyExpectationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExpectationLedger]
    order: list[str]

    def find(self, code: str) -> LegacyExpectationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExpectationLedger) -> None:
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

    def list(self) -> list[LegacyExpectationLedger]:
        out: list[LegacyExpectationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_expectation_ledger_store() -> LegacyExpectationLedgerStore:
    return MemoryLegacyExpectationLedgerStore(items={}, order=[])


@dataclass
class CachedLegacyExpectationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExpectationLedgerStore
    entries: dict[str, LegacyExpectationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExpectationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExpectationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExpectationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExpectationLedger]:
        return self.inner.list()


def new_cached_legacy_expectation_ledger_store(
    inner: MemoryLegacyExpectationLedgerStore,
    ttl: int,
    clock: Clock,
) -> LegacyExpectationLedgerStore:
    return CachedLegacyExpectationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExpectationLedgerQuery:
    """Selects legacy expectation ledgers. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExpectationLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExpectationLedger]) -> list[LegacyExpectationLedger]:
        matched: list[LegacyExpectationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_expectation_ledgers(
    store: LegacyExpectationLedgerStore,
    query: LegacyExpectationLedgerQuery,
) -> list[LegacyExpectationLedger]:
    return query.apply(store.list())


class LegacyExpectationLedgerStep(Protocol):
    """One step of the legacy expectation ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExpectationLedger, value: float) -> float: ...


@dataclass
class MinimumLegacyExpectationLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyExpectationLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLegacyExpectationLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyExpectationLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyExpectationLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExpectationLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyExpectationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExpectationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyExpectationLedgerEngine:
    """Runs the legacy expectation ledger steps in order and keeps a trace of each."""

    steps: list[LegacyExpectationLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyExpectationLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyExpectationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_expectation_ledger_engine(flags: Registry) -> LegacyExpectationLedgerEngine:
    return LegacyExpectationLedgerEngine(
        steps=[MinimumLegacyExpectationLedgerAdjuster(minimum=9.2), TieredLegacyExpectationLedgerAdjuster(bounds=[6814.0, 8090.0], rates=[1.03, 0.84]), FlaggedLegacyExpectationLedgerAdjuster(flags=flags, flag="legacy-expectation-ledger-capped", percent=1.9), CapLegacyExpectationLedgerAdjuster(cap=23823.0)],
        trace=[],
        floor=3.1,
        ceiling=69013.0,
    )


@dataclass
class LegacyExpectationLedgerView:
    """How screens and exports show a legacy expectation ledger."""

    code: str
    title: str
    country: str
    feature_name_text: str
    category: str
    score: str
    status_label: str


def to_legacy_expectation_ledger_view(item: LegacyExpectationLedger) -> LegacyExpectationLedgerView:
    return LegacyExpectationLedgerView(
        code=item.code,
        title=item.title,
        country=item.country,
        feature_name_text=item.feature_name,
        category=item.category,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_expectation_ledger_views(items: list[LegacyExpectationLedger]) -> list[LegacyExpectationLedgerView]:
    views: list[LegacyExpectationLedgerView] = []
    for item in items:
        views.append(to_legacy_expectation_ledger_view(item))
    return views


def sum_legacy_expectation_ledger_view(view: LegacyExpectationLedgerView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class LegacyExpectationLedgerCoordinator:
    """Moves legacy expectation ledgers through their life cycle and keeps a journal of what it did."""

    store: LegacyExpectationLedgerStore
    validator: LegacyExpectationLedgerValidator
    clock: Clock
    journal: list[str]
    engine: LegacyExpectationLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy expectation ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyExpectationLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy expectation ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyExpectationLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy expectation ledger {code} not found")
        result = self.engine.price(item)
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


def new_legacy_expectation_ledger_coordinator(
    store: LegacyExpectationLedgerStore,
    clock: Clock,
    flags: Registry,
) -> LegacyExpectationLedgerCoordinator:
    return LegacyExpectationLedgerCoordinator(
        store=store,
        validator=default_legacy_expectation_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_expectation_ledger_engine(flags),
    )


def legacy_expectation_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60051.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60051.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_expectation_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_adaptive_profile_allocations_for_ledger(items: list[AdaptiveProfileAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_legacy_expectation_ledgers_from_allocation(
    items: list[AdaptiveProfileAllocation],
) -> list[LegacyExpectationLedger]:
    out: list[LegacyExpectationLedger] = []
    for item in items:
        derived = new_legacy_expectation_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_legacy_expectation_ledger(item: LegacyExpectationLedger) -> str:
    return legacy_profile_summary_bucket(item.measured_value())
