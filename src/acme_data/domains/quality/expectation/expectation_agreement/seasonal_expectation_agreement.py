"""Seasonal expectation agreements: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalExpectationAgreementStatus(StrEnum):
    """Where a seasonal expectation agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalExpectationAgreement:
    """A seasonal expectation agreement as the expectation team keeps it."""

    code: str
    label: str
    created_at: int
    priority: int
    amount: float
    status: SeasonalExpectationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExpectationAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExpectationAgreementStatus) -> bool:
        match self.status:
            case SeasonalExpectationAgreementStatus.CREATED:
                match next_:
                    case SeasonalExpectationAgreementStatus.RETIRED:
                        return True
                return False
            case SeasonalExpectationAgreementStatus.VALIDATED:
                match next_:
                    case SeasonalExpectationAgreementStatus.PUBLISHED | SeasonalExpectationAgreementStatus.RETIRED:
                        return True
                return False
            case SeasonalExpectationAgreementStatus.PUBLISHED:
                match next_:
                    case SeasonalExpectationAgreementStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExpectationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal expectation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.priority) * float(self.created_at), 2)

    def copy(self) -> SeasonalExpectationAgreement:
        return SeasonalExpectationAgreement(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            priority=self.priority,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_expectation_agreement(code: str, label: str) -> SeasonalExpectationAgreement:
    """Starts a seasonal expectation agreement in status created."""
    return SeasonalExpectationAgreement(
        code=code,
        label=label,
        created_at=0,
        priority=0,
        amount=0.0,
        status=SeasonalExpectationAgreementStatus.CREATED,
    )


class SeasonalExpectationAgreementRule(Protocol):
    """A rule a seasonal expectation agreement must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExpectationAgreement) -> list[str]: ...


@dataclass
class SeasonalExpectationAgreementAmountRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExpectationAgreement) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExpectationAgreementPriorityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExpectationAgreement) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExpectationAgreementLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalExpectationAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExpectationAgreementRequiredLabelRule:
    message: str

    def check(self, item: SeasonalExpectationAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExpectationAgreementCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalExpectationAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalExpectationAgreementValidator:
    """Runs every rule of a seasonal expectation agreement."""

    rules: list[SeasonalExpectationAgreementRule]

    def validate(self, item: SeasonalExpectationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExpectationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExpectationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_expectation_agreement_validator() -> SeasonalExpectationAgreementValidator:
    return SeasonalExpectationAgreementValidator(
        rules=[SeasonalExpectationAgreementAmountRangeRule(min=7.0, max=1939.7), SeasonalExpectationAgreementPriorityRangeRule(min=32, max=255), SeasonalExpectationAgreementLabelLengthRule(max_length=255), SeasonalExpectationAgreementRequiredLabelRule(message="seasonal expectation agreement needs this field"), SeasonalExpectationAgreementCodePrefixRule(prefix="OPS")],
    )


class SeasonalExpectationAgreementStore(Protocol):
    """Keeps seasonal expectation agreements by code."""

    def find(self, code: str) -> SeasonalExpectationAgreement | None: ...

    def save(self, item: SeasonalExpectationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExpectationAgreement]: ...


@dataclass
class MemorySeasonalExpectationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExpectationAgreement]
    order: list[str]

    def find(self, code: str) -> SeasonalExpectationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExpectationAgreement) -> None:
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

    def list(self) -> list[SeasonalExpectationAgreement]:
        out: list[SeasonalExpectationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_expectation_agreement_store() -> SeasonalExpectationAgreementStore:
    return MemorySeasonalExpectationAgreementStore(items={}, order=[])


@dataclass
class CachedSeasonalExpectationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExpectationAgreementStore
    entries: dict[str, SeasonalExpectationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExpectationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExpectationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExpectationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExpectationAgreement]:
        return self.inner.list()


def new_cached_seasonal_expectation_agreement_store(
    inner: MemorySeasonalExpectationAgreementStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExpectationAgreementStore:
    return CachedSeasonalExpectationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExpectationAgreementQuery:
    """Selects seasonal expectation agreements. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExpectationAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExpectationAgreement]) -> list[SeasonalExpectationAgreement]:
        matched: list[SeasonalExpectationAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_expectation_agreements(
    store: SeasonalExpectationAgreementStore,
    query: SeasonalExpectationAgreementQuery,
) -> list[SeasonalExpectationAgreement]:
    return query.apply(store.list())


class SeasonalExpectationAgreementStep(Protocol):
    """One step of the seasonal expectation agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float: ...


@dataclass
class TieredSeasonalExpectationAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelSeasonalExpectationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalExpectationAgreementCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentSeasonalExpectationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalExpectationAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalExpectationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExpectationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExpectationAgreementEngine:
    """Runs the seasonal expectation agreement steps in order and keeps a trace of each."""

    steps: list[SeasonalExpectationAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalExpectationAgreement) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExpectationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_expectation_agreement_engine(flags: Registry) -> SeasonalExpectationAgreementEngine:
    return SeasonalExpectationAgreementEngine(
        steps=[TieredSeasonalExpectationAgreementAdjuster(bounds=[3450.0, 4133.0], rates=[1.04, 0.81]), LabelSeasonalExpectationAgreementAdjuster(factors={"central": 1.01}), SeasonalExpectationAgreementCreatedAtOffsetAdjuster(weight=1.39), PercentSeasonalExpectationAgreementAdjuster(percent=3.2), CapSeasonalExpectationAgreementAdjuster(cap=46880.0), FlaggedSeasonalExpectationAgreementAdjuster(flags=flags, flag="seasonal-expectation-agreement-capped", percent=3.8)],
        trace=[],
        floor=2.7,
        ceiling=58088.3,
    )


@dataclass
class SeasonalExpectationAgreementView:
    """How screens and exports show a seasonal expectation agreement."""

    code: str
    label: str
    created_at_text: str
    priority_text: str
    amount_text: str
    status_label: str


def to_seasonal_expectation_agreement_view(item: SeasonalExpectationAgreement) -> SeasonalExpectationAgreementView:
    return SeasonalExpectationAgreementView(
        code=item.code,
        label=item.label,
        created_at_text=str(item.created_at),
        priority_text=str(item.priority),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_expectation_agreement_views(
    items: list[SeasonalExpectationAgreement],
) -> list[SeasonalExpectationAgreementView]:
    views: list[SeasonalExpectationAgreementView] = []
    for item in items:
        views.append(to_seasonal_expectation_agreement_view(item))
    return views


def sum_seasonal_expectation_agreement_view(view: SeasonalExpectationAgreementView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_priority = int(view.priority_text)
    parsed_amount = float(view.amount_text)
    return float(parsed_created_at) + float(parsed_priority) + parsed_amount


@dataclass
class SeasonalExpectationAgreementCoordinator:
    """Moves seasonal expectation agreements through their life cycle and keeps a journal of what it did."""

    store: SeasonalExpectationAgreementStore
    validator: SeasonalExpectationAgreementValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExpectationAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExpectationAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExpectationAgreementStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal expectation agreement {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_expectation_agreement_coordinator(
    store: SeasonalExpectationAgreementStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExpectationAgreementCoordinator:
    return SeasonalExpectationAgreementCoordinator(
        store=store,
        validator=default_seasonal_expectation_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_expectation_agreement_engine(flags),
    )


def normalize_seasonal_expectation_agreement_code(code: str) -> str:
    """Puts a seasonal expectation agreement code in its canonical SEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEA-"):
        return clean
    return f"SEA-{clean.replace(' ', '-')}"


def seasonal_expectation_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
