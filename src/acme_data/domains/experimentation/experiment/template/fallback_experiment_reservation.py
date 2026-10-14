"""Fallback experiment reservations: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.plan.batched_exposure_plan import BatchedExposurePlan
from acme_data.domains.experimentation.exposure.plan.strict_exposure_checkpoint import (
    strict_exposure_checkpoint_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackExperimentReservationStatus(StrEnum):
    """Where a fallback experiment reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackExperimentReservation:
    """A fallback experiment reservation. Its code is unique within a tenant."""

    code: str
    label: str
    pinned: bool
    description: str
    accuracy: float
    budget: float
    archived: bool
    status: FallbackExperimentReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExperimentReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackExperimentReservationStatus) -> bool:
        match self.status:
            case FallbackExperimentReservationStatus.NEW:
                return next_ == FallbackExperimentReservationStatus.QUEUED
            case FallbackExperimentReservationStatus.QUEUED:
                match next_:
                    case FallbackExperimentReservationStatus.FAILED:
                        return True
                return False
            case FallbackExperimentReservationStatus.RUNNING:
                match next_:
                    case FallbackExperimentReservationStatus.DONE | FallbackExperimentReservationStatus.FAILED:
                        return True
                return False
            case FallbackExperimentReservationStatus.DONE:
                match next_:
                    case FallbackExperimentReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExperimentReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback experiment reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(self.budget - self.accuracy, 2)

    def copy(self) -> FallbackExperimentReservation:
        return FallbackExperimentReservation(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            description=self.description,
            accuracy=self.accuracy,
            budget=self.budget,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_experiment_reservation(code: str, label: str) -> FallbackExperimentReservation:
    """Starts a fallback experiment reservation in status new."""
    return FallbackExperimentReservation(
        code=code,
        label=label,
        pinned=False,
        description="",
        accuracy=0.0,
        budget=0.0,
        archived=False,
        status=FallbackExperimentReservationStatus.NEW,
    )


class FallbackExperimentReservationRule(Protocol):
    """A rule a fallback experiment reservation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExperimentReservation) -> list[str]: ...


@dataclass
class FallbackExperimentReservationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExperimentReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExperimentReservationBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FallbackExperimentReservation) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExperimentReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackExperimentReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class FallbackExperimentReservationRequiredCodeRule:
    message: str

    def check(self, item: FallbackExperimentReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExperimentReservationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: FallbackExperimentReservation) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackExperimentReservationPinnedGuardRule:
    limit: float

    def check(self, item: FallbackExperimentReservation) -> list[str]:
        if item.pinned and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FallbackExperimentReservationValidator:
    """Runs every rule of a fallback experiment reservation."""

    rules: list[FallbackExperimentReservationRule]

    def validate(self, item: FallbackExperimentReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackExperimentReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExperimentReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_experiment_reservation_validator() -> FallbackExperimentReservationValidator:
    return FallbackExperimentReservationValidator(
        rules=[FallbackExperimentReservationCodePrefixRule(prefix="OPS"), FallbackExperimentReservationBudgetRangeRule(min=0.8, max=1174.0), FallbackExperimentReservationAllowedCodeRule(allowed=[]), FallbackExperimentReservationRequiredCodeRule(message="fallback experiment reservation needs this field"), FallbackExperimentReservationAccuracyRangeRule(min=2.3, max=4353.0), FallbackExperimentReservationPinnedGuardRule(limit=6.4)],
    )


class FallbackExperimentReservationStore(Protocol):
    """Keeps fallback experiment reservations by code."""

    def find(self, code: str) -> FallbackExperimentReservation | None: ...

    def save(self, item: FallbackExperimentReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExperimentReservation]: ...


@dataclass
class MemoryFallbackExperimentReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExperimentReservation]
    order: list[str]

    def find(self, code: str) -> FallbackExperimentReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExperimentReservation) -> None:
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

    def list(self) -> list[FallbackExperimentReservation]:
        out: list[FallbackExperimentReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_experiment_reservation_store() -> FallbackExperimentReservationStore:
    return MemoryFallbackExperimentReservationStore(items={}, order=[])


@dataclass
class CachedFallbackExperimentReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExperimentReservationStore
    entries: dict[str, FallbackExperimentReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExperimentReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExperimentReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExperimentReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExperimentReservation]:
        return self.inner.list()


def new_cached_fallback_experiment_reservation_store(
    inner: MemoryFallbackExperimentReservationStore,
    ttl: int,
    clock: Clock,
) -> FallbackExperimentReservationStore:
    return CachedFallbackExperimentReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExperimentReservationQuery:
    """Selects fallback experiment reservations. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExperimentReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExperimentReservation]) -> list[FallbackExperimentReservation]:
        matched: list[FallbackExperimentReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_experiment_reservations(
    store: FallbackExperimentReservationStore,
    query: FallbackExperimentReservationQuery,
) -> list[FallbackExperimentReservation]:
    return query.apply(store.list())


class FallbackExperimentReservationModifier(Protocol):
    """One step of the fallback experiment reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float: ...


@dataclass
class PercentFallbackExperimentReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackExperimentReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackExperimentReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackExperimentReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackExperimentReservationBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedFallbackExperimentReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackExperimentReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackExperimentReservationEngine:
    """Runs the fallback experiment reservation steps in order and keeps a trace of each."""

    steps: list[FallbackExperimentReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackExperimentReservation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackExperimentReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_experiment_reservation_engine(flags: Registry) -> FallbackExperimentReservationEngine:
    return FallbackExperimentReservationEngine(
        steps=[PercentFallbackExperimentReservationAdjuster(percent=0.3), RoundingFallbackExperimentReservationAdjuster(step=5.0), MinimumFallbackExperimentReservationAdjuster(minimum=1.2), CapFallbackExperimentReservationAdjuster(cap=36649.0), FallbackExperimentReservationBudgetOffsetAdjuster(weight=0.36), FlaggedFallbackExperimentReservationAdjuster(flags=flags, flag="fallback-experiment-reservation-seasonal", percent=-2.9)],
        trace=[],
        floor=2.3,
        ceiling=82006.3,
    )


@dataclass
class FallbackExperimentReservationView:
    """How screens and exports show a fallback experiment reservation."""

    code: str
    label: str
    pinned: str
    description: str
    accuracy: str
    budget: str
    archived_text: str
    status_label: str


def to_fallback_experiment_reservation_view(
    item: FallbackExperimentReservation,
) -> FallbackExperimentReservationView:
    return FallbackExperimentReservationView(
        code=truncate(item.code, 80),
        label=item.label,
        pinned=f"{item.pinned}",
        description=truncate(item.description, 64),
        accuracy=format(item.accuracy, ".2f"),
        budget=format(item.budget, ".2f"),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_experiment_reservation_views(
    items: list[FallbackExperimentReservation],
) -> list[FallbackExperimentReservationView]:
    views: list[FallbackExperimentReservationView] = []
    for item in items:
        views.append(to_fallback_experiment_reservation_view(item))
    return views


def sum_fallback_experiment_reservation_view(view: FallbackExperimentReservationView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget)
    return parsed_accuracy + parsed_budget


@dataclass
class FallbackExperimentReservationReport:
    """Totals of fallback experiment reservations by label."""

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


def build_fallback_experiment_reservation_report(
    title: str,
    items: list[FallbackExperimentReservation],
    clock: Clock,
) -> FallbackExperimentReservationReport:
    groups: dict[str, list[FallbackExperimentReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackExperimentReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return FallbackExperimentReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackExperimentReservationService:
    """Moves fallback experiment reservations through their life cycle and keeps a journal of what it did."""

    store: FallbackExperimentReservationStore
    validator: FallbackExperimentReservationValidator
    clock: Clock
    journal: list[str]
    engine: FallbackExperimentReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback experiment reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackExperimentReservationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback experiment reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackExperimentReservationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback experiment reservation {code} not found")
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


def new_fallback_experiment_reservation_service(
    store: FallbackExperimentReservationStore,
    clock: Clock,
    flags: Registry,
) -> FallbackExperimentReservationService:
    return FallbackExperimentReservationService(
        store=store,
        validator=default_fallback_experiment_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_experiment_reservation_engine(flags),
    )


def probe_fallback_experiment_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-experiment-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_experiment_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def fallback_experiment_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84720.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84720.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_exposure_plans_for_reservation(items: list[BatchedExposurePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_fallback_experiment_reservations_from_plan(
    items: list[BatchedExposurePlan],
) -> list[FallbackExperimentReservation]:
    out: list[FallbackExperimentReservation] = []
    for item in items:
        derived = new_fallback_experiment_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_fallback_experiment_reservation(item: FallbackExperimentReservation) -> float:
    return strict_exposure_checkpoint_weight(8, True)
