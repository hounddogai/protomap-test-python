"""Guardrail allocations: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.allocation.experiment_allocation import (
    experiment_allocation_weight,
)
from acme_data.domains.experimentation.experiment.allocation.seasonal_experiment_review import (
    SeasonalExperimentReview,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailAllocationStatus(StrEnum):
    """Where a guardrail allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailAllocation:
    """The record of a guardrail allocation and its current status."""

    code: str
    label: str
    version: int
    timezone: str
    weight: float
    description: str
    locale: str
    title: str
    priority: int
    status: GuardrailAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailAllocationStatus) -> bool:
        match self.status:
            case GuardrailAllocationStatus.CREATED:
                return next_ == GuardrailAllocationStatus.PUBLISHED
            case GuardrailAllocationStatus.VALIDATED:
                match next_:
                    case GuardrailAllocationStatus.PUBLISHED:
                        return True
                return False
            case GuardrailAllocationStatus.PUBLISHED:
                return next_ == GuardrailAllocationStatus.RETIRED
        return False

    def move_to(self, next_: GuardrailAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(float(self.version) - self.weight, 2)

    def copy(self) -> GuardrailAllocation:
        return GuardrailAllocation(
            code=self.code,
            label=self.label,
            version=self.version,
            timezone=self.timezone,
            weight=self.weight,
            description=self.description,
            locale=self.locale,
            title=self.title,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_guardrail_allocation(code: str, label: str) -> GuardrailAllocation:
    """Starts a guardrail allocation in status created."""
    return GuardrailAllocation(
        code=code,
        label=label,
        version=0,
        timezone="",
        weight=0.0,
        description="",
        locale="",
        title="",
        priority=0,
        status=GuardrailAllocationStatus.CREATED,
    )


class GuardrailAllocationRule(Protocol):
    """A rule a guardrail allocation must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailAllocation) -> list[str]: ...


@dataclass
class GuardrailAllocationVersionRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailAllocation) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class GuardrailAllocationRequiredCodeRule:
    message: str

    def check(self, item: GuardrailAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailAllocationRequiredDescriptionRule:
    message: str

    def check(self, item: GuardrailAllocation) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailAllocationTimezoneLengthRule:
    max_length: int

    def check(self, item: GuardrailAllocation) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailAllocationValidator:
    """Runs every rule of a guardrail allocation."""

    rules: list[GuardrailAllocationRule]

    def validate(self, item: GuardrailAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_allocation_validator() -> GuardrailAllocationValidator:
    return GuardrailAllocationValidator(
        rules=[GuardrailAllocationVersionRangeRule(min=32, max=3600), GuardrailAllocationRequiredCodeRule(message="guardrail allocation needs an entry"), GuardrailAllocationRequiredDescriptionRule(message="guardrail allocation needs this field"), GuardrailAllocationTimezoneLengthRule(max_length=3600)],
    )


class GuardrailAllocationStore(Protocol):
    """Keeps guardrail allocations by code."""

    def find(self, code: str) -> GuardrailAllocation | None: ...

    def save(self, item: GuardrailAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailAllocation]: ...


@dataclass
class MemoryGuardrailAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailAllocation]
    order: list[str]

    def find(self, code: str) -> GuardrailAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailAllocation) -> None:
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

    def list(self) -> list[GuardrailAllocation]:
        out: list[GuardrailAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_allocation_store() -> GuardrailAllocationStore:
    return MemoryGuardrailAllocationStore(items={}, order=[])


@dataclass
class CachedGuardrailAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailAllocationStore
    entries: dict[str, GuardrailAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailAllocation]:
        return self.inner.list()


def new_cached_guardrail_allocation_store(
    inner: MemoryGuardrailAllocationStore,
    ttl: int,
    clock: Clock,
) -> GuardrailAllocationStore:
    return CachedGuardrailAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GuardrailAllocationQuery:
    """Selects guardrail allocations. Empty fields match all."""

    locale: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailAllocation]) -> list[GuardrailAllocation]:
        matched: list[GuardrailAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_allocations(
    store: GuardrailAllocationStore,
    query: GuardrailAllocationQuery,
) -> list[GuardrailAllocation]:
    return query.apply(store.list())


class GuardrailAllocationFactor(Protocol):
    """One step of the guardrail allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailAllocation, value: float) -> float: ...


@dataclass
class LocaleGuardrailAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GuardrailAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGuardrailAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGuardrailAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GuardrailAllocationEngine:
    """Runs the guardrail allocation steps in order and keeps a trace of each."""

    steps: list[GuardrailAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailAllocation) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_allocation_engine() -> GuardrailAllocationEngine:
    return GuardrailAllocationEngine(
        steps=[LocaleGuardrailAllocationAdjuster(factors={"retail": 1.01, "central": 0.87, "south": 1.07}), CapGuardrailAllocationAdjuster(cap=24641.0), TieredGuardrailAllocationAdjuster(bounds=[2290.0, 4693.0, 7100.0, 7251.0], rates=[0.82, 0.91, 1.0, 1.07])],
        trace=[],
        floor=1.7,
        ceiling=79337.9,
    )


@dataclass
class GuardrailAllocationView:
    """How screens and exports show a guardrail allocation."""

    code_text: str
    label_text: str
    version: str
    timezone: str
    weight: str
    description: str
    locale_text: str
    title: str
    priority_text: str
    status_label: str


def to_guardrail_allocation_view(item: GuardrailAllocation) -> GuardrailAllocationView:
    return GuardrailAllocationView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        version=str(item.version),
        timezone=item.timezone,
        weight=format(item.weight, ".2f"),
        description=truncate(item.description, 120),
        locale_text=truncate(item.locale, 80),
        title=truncate(item.title, 80),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_allocation_views(items: list[GuardrailAllocation]) -> list[GuardrailAllocationView]:
    views: list[GuardrailAllocationView] = []
    for item in items:
        views.append(to_guardrail_allocation_view(item))
    return views


def sum_guardrail_allocation_view(view: GuardrailAllocationView) -> float:
    parsed_version = int(view.version)
    parsed_weight = float(view.weight)
    parsed_priority = int(view.priority_text)
    return float(parsed_version) + parsed_weight + float(parsed_priority)


@dataclass
class GuardrailAllocationReport:
    """Totals of guardrail allocations by locale."""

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


def build_guardrail_allocation_report(
    title: str,
    items: list[GuardrailAllocation],
    clock: Clock,
) -> GuardrailAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailAllocationService:
    """Moves guardrail allocations through their life cycle and keeps a journal of what it did."""

    store: GuardrailAllocationStore
    validator: GuardrailAllocationValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailAllocationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailAllocationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail allocation {code} not found")
        result = self.engine.run(item)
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


def new_guardrail_allocation_service(store: GuardrailAllocationStore, clock: Clock) -> GuardrailAllocationService:
    return GuardrailAllocationService(
        store=store,
        validator=default_guardrail_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_allocation_engine(),
    )


def guardrail_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def guardrail_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_guardrail_allocation(score: float) -> str:
    """Names the band a guardrail allocation score falls in."""
    if score < 28.5:
        return "low"
    if score < 42.3:
        return "medium"
    if score < 88.8:
        return "critical"
    return "high"


def summarize_seasonal_experiment_reviews_for_allocation(items: list[SeasonalExperimentReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_guardrail_allocations_from_review(items: list[SeasonalExperimentReview]) -> list[GuardrailAllocation]:
    out: list[GuardrailAllocation] = []
    for item in items:
        derived = new_guardrail_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_guardrail_allocation(item: GuardrailAllocation) -> float:
    return experiment_allocation_weight(7, True)
