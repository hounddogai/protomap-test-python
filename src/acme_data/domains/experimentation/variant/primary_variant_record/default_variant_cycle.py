"""Default variant cycles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_draft.capped_experiment_draft import (
    CappedExperimentDraft,
)
from acme_data.domains.experimentation.experiment.experiment_draft.global_experiment_variance import (
    classify_global_experiment_variance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DefaultVariantCycleStatus(StrEnum):
    """Where a default variant cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultVariantCycle:
    """A default variant cycle. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    accuracy: float
    discount: float
    title: str
    source: str
    duration_minutes: int
    sample_rate: float
    status: DefaultVariantCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultVariantCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultVariantCycleStatus) -> bool:
        match self.status:
            case DefaultVariantCycleStatus.OPEN:
                match next_:
                    case DefaultVariantCycleStatus.RESOLVED | DefaultVariantCycleStatus.ARCHIVED:
                        return True
                return False
            case DefaultVariantCycleStatus.IN_REVIEW:
                return next_ == DefaultVariantCycleStatus.RESOLVED or next_ == DefaultVariantCycleStatus.ARCHIVED
            case DefaultVariantCycleStatus.RESOLVED:
                return next_ == DefaultVariantCycleStatus.REOPENED
            case DefaultVariantCycleStatus.REOPENED:
                match next_:
                    case DefaultVariantCycleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultVariantCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default variant cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default variant cycle'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.cost - self.discount, 2)

    def copy(self) -> DefaultVariantCycle:
        return DefaultVariantCycle(
            code=self.code,
            label=self.label,
            cost=self.cost,
            accuracy=self.accuracy,
            discount=self.discount,
            title=self.title,
            source=self.source,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_variant_cycle(code: str, label: str) -> DefaultVariantCycle:
    """Starts a default variant cycle in status open."""
    return DefaultVariantCycle(
        code=code,
        label=label,
        cost=0.0,
        accuracy=0.0,
        discount=0.0,
        title="",
        source="",
        duration_minutes=0,
        sample_rate=0.0,
        status=DefaultVariantCycleStatus.OPEN,
    )


class DefaultVariantCycleRule(Protocol):
    """A rule a default variant cycle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultVariantCycle) -> list[str]: ...


@dataclass
class DefaultVariantCycleRequiredCodeRule:
    message: str

    def check(self, item: DefaultVariantCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultVariantCycleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DefaultVariantCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class DefaultVariantCycleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultVariantCycle) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DefaultVariantCycleRequiredLabelRule:
    message: str

    def check(self, item: DefaultVariantCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultVariantCycleLabelLengthRule:
    max_length: int

    def check(self, item: DefaultVariantCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultVariantCycleValidator:
    """Runs every rule of a default variant cycle."""

    rules: list[DefaultVariantCycleRule]

    def validate(self, item: DefaultVariantCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultVariantCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultVariantCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_variant_cycle_validator() -> DefaultVariantCycleValidator:
    return DefaultVariantCycleValidator(
        rules=[DefaultVariantCycleRequiredCodeRule(message="default variant cycle needs an entry"), DefaultVariantCycleAllowedTitleRule(allowed=[]), DefaultVariantCycleDiscountRangeRule(min=4.4, max=701.1), DefaultVariantCycleRequiredLabelRule(message="default variant cycle needs an entry"), DefaultVariantCycleLabelLengthRule(max_length=3600)],
    )


class DefaultVariantCycleStore(Protocol):
    """Keeps default variant cycles by code."""

    def find(self, code: str) -> DefaultVariantCycle | None: ...

    def save(self, item: DefaultVariantCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultVariantCycle]: ...


@dataclass
class MemoryDefaultVariantCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultVariantCycle]
    order: list[str]

    def find(self, code: str) -> DefaultVariantCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultVariantCycle) -> None:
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

    def list(self) -> list[DefaultVariantCycle]:
        out: list[DefaultVariantCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_variant_cycle_store() -> DefaultVariantCycleStore:
    return MemoryDefaultVariantCycleStore(items={}, order=[])


@dataclass
class CachedDefaultVariantCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultVariantCycleStore
    entries: dict[str, DefaultVariantCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultVariantCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultVariantCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultVariantCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultVariantCycle]:
        return self.inner.list()


def new_cached_default_variant_cycle_store(
    inner: MemoryDefaultVariantCycleStore,
    ttl: int,
    clock: Clock,
) -> DefaultVariantCycleStore:
    return CachedDefaultVariantCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultVariantCycleQuery:
    """Selects default variant cycles. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultVariantCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultVariantCycle]) -> list[DefaultVariantCycle]:
        matched: list[DefaultVariantCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_variant_cycles(
    store: DefaultVariantCycleStore,
    query: DefaultVariantCycleQuery,
) -> list[DefaultVariantCycle]:
    return query.apply(store.list())


class DefaultVariantCycleFactor(Protocol):
    """One step of the default variant cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultVariantCycle, value: float) -> float: ...


@dataclass
class CapDefaultVariantCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultVariantCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceDefaultVariantCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DefaultVariantCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultVariantCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultVariantCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultVariantCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultVariantCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultVariantCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultVariantCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultVariantCycleEngine:
    """Runs the default variant cycle steps in order and keeps a trace of each."""

    steps: list[DefaultVariantCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultVariantCycle) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DefaultVariantCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_variant_cycle_engine() -> DefaultVariantCycleEngine:
    return DefaultVariantCycleEngine(
        steps=[CapDefaultVariantCycleAdjuster(cap=16699.0), SourceDefaultVariantCycleAdjuster(factors={"online": 0.79}), RoundingDefaultVariantCycleAdjuster(step=0.5), TieredDefaultVariantCycleAdjuster(bounds=[910.0, 3510.0, 4266.0, 7698.0], rates=[1.09, 1.0, 0.98, 1.09]), MinimumDefaultVariantCycleAdjuster(minimum=40.6)],
        trace=[],
        floor=2.5,
        ceiling=27562.4,
    )


@dataclass
class DefaultVariantCycleView:
    """How screens and exports show a default variant cycle."""

    code: str
    label_text: str
    cost_text: str
    accuracy_text: str
    discount: str
    title: str
    source: str
    duration_minutes_text: str
    sample_rate_text: str
    status_label: str


def to_default_variant_cycle_view(item: DefaultVariantCycle) -> DefaultVariantCycleView:
    return DefaultVariantCycleView(
        code=item.code,
        label_text=truncate(item.label, 40),
        cost_text=format(item.cost, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        discount=format(item.discount, ".2f"),
        title=item.title,
        source=item.source,
        duration_minutes_text=str(item.duration_minutes),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_variant_cycle_views(items: list[DefaultVariantCycle]) -> list[DefaultVariantCycleView]:
    views: list[DefaultVariantCycleView] = []
    for item in items:
        views.append(to_default_variant_cycle_view(item))
    return views


def sum_default_variant_cycle_view(view: DefaultVariantCycleView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_discount = float(view.discount)
    return parsed_cost + parsed_accuracy + parsed_discount


@dataclass
class DefaultVariantCycleWorkflow:
    """Moves default variant cycles through their life cycle and keeps a journal of what it did."""

    store: DefaultVariantCycleStore
    validator: DefaultVariantCycleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultVariantCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default variant cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultVariantCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default variant cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultVariantCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default variant cycle {code} not found")
        result = self.engine.compute(item)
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


def new_default_variant_cycle_workflow(
    store: DefaultVariantCycleStore,
    clock: Clock,
) -> DefaultVariantCycleWorkflow:
    return DefaultVariantCycleWorkflow(
        store=store,
        validator=default_default_variant_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_default_variant_cycle_engine(),
    )


def classify_default_variant_cycle(score: float) -> str:
    """Names the band a default variant cycle score falls in."""
    if score < 5.9:
        return "minimal"
    if score < 49.6:
        return "low"
    if score < 73.6:
        return "critical"
    return "high"


def default_variant_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_experiment_drafts_for_cycle(items: list[CappedExperimentDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_default_variant_cycles_from_draft(items: list[CappedExperimentDraft]) -> list[DefaultVariantCycle]:
    out: list[DefaultVariantCycle] = []
    for item in items:
        derived = new_default_variant_cycle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_default_variant_cycle(item: DefaultVariantCycle) -> str:
    return classify_global_experiment_variance(item.net_exposure())
