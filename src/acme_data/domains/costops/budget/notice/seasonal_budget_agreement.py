"""Seasonal budget agreements: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.entry.adaptive_idle_cluster_reservation import (
    AdaptiveIdleClusterReservation,
    adaptive_idle_cluster_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalBudgetAgreementStatus(StrEnum):
    """Where a seasonal budget agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalBudgetAgreement:
    """The record of a seasonal budget agreement and its current status."""

    code: str
    label: str
    revision: int
    quantity: int
    cost: float
    source: str
    phone: str
    segment: str
    sequence: int
    duration_minutes: int
    status: SeasonalBudgetAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBudgetAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBudgetAgreementStatus) -> bool:
        match self.status:
            case SeasonalBudgetAgreementStatus.NEW:
                return next_ == SeasonalBudgetAgreementStatus.RUNNING or next_ == SeasonalBudgetAgreementStatus.FAILED
            case SeasonalBudgetAgreementStatus.QUEUED:
                return next_ == SeasonalBudgetAgreementStatus.FAILED
            case SeasonalBudgetAgreementStatus.RUNNING:
                return next_ == SeasonalBudgetAgreementStatus.DONE
            case SeasonalBudgetAgreementStatus.DONE:
                return next_ == SeasonalBudgetAgreementStatus.FAILED
        return False

    def move_to(self, next_: SeasonalBudgetAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal budget agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(self.cost - float(self.quantity), 2)

    def copy(self) -> SeasonalBudgetAgreement:
        return SeasonalBudgetAgreement(
            code=self.code,
            label=self.label,
            revision=self.revision,
            quantity=self.quantity,
            cost=self.cost,
            source=self.source,
            phone=self.phone,
            segment=self.segment,
            sequence=self.sequence,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_budget_agreement(code: str, label: str) -> SeasonalBudgetAgreement:
    """Starts a seasonal budget agreement in status new."""
    return SeasonalBudgetAgreement(
        code=code,
        label=label,
        revision=0,
        quantity=0,
        cost=0.0,
        source="",
        phone="",
        segment="",
        sequence=0,
        duration_minutes=0,
        status=SeasonalBudgetAgreementStatus.NEW,
    )


class SeasonalBudgetAgreementRule(Protocol):
    """A rule a seasonal budget agreement must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBudgetAgreement) -> list[str]: ...


@dataclass
class SeasonalBudgetAgreementPhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalBudgetAgreement) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBudgetAgreementLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalBudgetAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBudgetAgreementSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalBudgetAgreement) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBudgetAgreementRequiredLabelRule:
    message: str

    def check(self, item: SeasonalBudgetAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetAgreementRequiredSourceRule:
    message: str

    def check(self, item: SeasonalBudgetAgreement) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetAgreementSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalBudgetAgreement) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalBudgetAgreementValidator:
    """Runs every rule of a seasonal budget agreement."""

    rules: list[SeasonalBudgetAgreementRule]

    def validate(self, item: SeasonalBudgetAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalBudgetAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBudgetAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_budget_agreement_validator() -> SeasonalBudgetAgreementValidator:
    return SeasonalBudgetAgreementValidator(
        rules=[SeasonalBudgetAgreementPhoneLengthRule(max_length=120), SeasonalBudgetAgreementLabelLengthRule(max_length=255), SeasonalBudgetAgreementSourceLengthRule(max_length=80), SeasonalBudgetAgreementRequiredLabelRule(message="seasonal budget agreement needs a value"), SeasonalBudgetAgreementRequiredSourceRule(message="seasonal budget agreement needs this field"), SeasonalBudgetAgreementSequenceRangeRule(min=16, max=32)],
    )


class SeasonalBudgetAgreementStore(Protocol):
    """Keeps seasonal budget agreements by code."""

    def find(self, code: str) -> SeasonalBudgetAgreement | None: ...

    def save(self, item: SeasonalBudgetAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalBudgetAgreement]: ...


@dataclass
class MemorySeasonalBudgetAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalBudgetAgreement]
    order: list[str]

    def find(self, code: str) -> SeasonalBudgetAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalBudgetAgreement) -> None:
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

    def list(self) -> list[SeasonalBudgetAgreement]:
        out: list[SeasonalBudgetAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_budget_agreement_store() -> SeasonalBudgetAgreementStore:
    return MemorySeasonalBudgetAgreementStore(items={}, order=[])


@dataclass
class CachedSeasonalBudgetAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalBudgetAgreementStore
    entries: dict[str, SeasonalBudgetAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalBudgetAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalBudgetAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalBudgetAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalBudgetAgreement]:
        return self.inner.list()


def new_cached_seasonal_budget_agreement_store(
    inner: MemorySeasonalBudgetAgreementStore,
    ttl: int,
    clock: Clock,
) -> SeasonalBudgetAgreementStore:
    return CachedSeasonalBudgetAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalBudgetAgreementQuery:
    """Selects seasonal budget agreements. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalBudgetAgreement) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalBudgetAgreement]) -> list[SeasonalBudgetAgreement]:
        matched: list[SeasonalBudgetAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_budget_agreements(
    store: SeasonalBudgetAgreementStore,
    query: SeasonalBudgetAgreementQuery,
) -> list[SeasonalBudgetAgreement]:
    return query.apply(store.list())


class SeasonalBudgetAgreementModifier(Protocol):
    """One step of the seasonal budget agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalBudgetAgreement, value: float) -> float: ...


@dataclass
class SeasonalBudgetAgreementCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: SeasonalBudgetAgreement, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class RoundingSeasonalBudgetAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalBudgetAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalBudgetAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalBudgetAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalBudgetAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalBudgetAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalBudgetAgreementEngine:
    """Runs the seasonal budget agreement steps in order and keeps a trace of each."""

    steps: list[SeasonalBudgetAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalBudgetAgreement) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[SeasonalBudgetAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_budget_agreement_engine(flags: Registry) -> SeasonalBudgetAgreementEngine:
    return SeasonalBudgetAgreementEngine(
        steps=[SeasonalBudgetAgreementCostOffsetAdjuster(weight=0.82), RoundingSeasonalBudgetAgreementAdjuster(step=0.05), TieredSeasonalBudgetAgreementAdjuster(bounds=[2213.0, 2432.0, 6799.0, 6924.0], rates=[0.95, 0.92, 1.15, 1.15]), FlaggedSeasonalBudgetAgreementAdjuster(flags=flags, flag="seasonal-budget-agreement-pending", percent=9.3)],
        trace=[],
        floor=2.4,
        ceiling=67868.1,
    )


@dataclass
class SeasonalBudgetAgreementView:
    """How screens and exports show a seasonal budget agreement."""

    code: str
    label: str
    revision: str
    quantity_text: str
    cost: str
    source: str
    phone: str
    segment: str
    sequence: str
    duration_minutes: str
    status_label: str


def to_seasonal_budget_agreement_view(item: SeasonalBudgetAgreement) -> SeasonalBudgetAgreementView:
    return SeasonalBudgetAgreementView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 64),
        revision=str(item.revision),
        quantity_text=str(item.quantity),
        cost=format(item.cost, ".2f"),
        source=item.source,
        phone=item.phone,
        segment=item.segment,
        sequence=str(item.sequence),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_budget_agreement_views(items: list[SeasonalBudgetAgreement]) -> list[SeasonalBudgetAgreementView]:
    views: list[SeasonalBudgetAgreementView] = []
    for item in items:
        views.append(to_seasonal_budget_agreement_view(item))
    return views


def sum_seasonal_budget_agreement_view(view: SeasonalBudgetAgreementView) -> float:
    parsed_revision = int(view.revision)
    parsed_quantity = int(view.quantity_text)
    parsed_cost = float(view.cost)
    return float(parsed_revision) + float(parsed_quantity) + parsed_cost


def seasonal_budget_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_budget_agreement(score: float) -> str:
    """Names the band a seasonal budget agreement score falls in."""
    if score < 37.4:
        return "ok"
    if score < 77.4:
        return "watch"
    if score < 85.7:
        return "low"
    return "medium"


def probe_seasonal_budget_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-budget-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_idle_cluster_reservations_for_agreement(
    items: list[AdaptiveIdleClusterReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_seasonal_budget_agreements_from_reservation(
    items: list[AdaptiveIdleClusterReservation],
) -> list[SeasonalBudgetAgreement]:
    out: list[SeasonalBudgetAgreement] = []
    for item in items:
        derived = new_seasonal_budget_agreement(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_seasonal_budget_agreement(item: SeasonalBudgetAgreement) -> float:
    return adaptive_idle_cluster_reservation_weight(2, True)
