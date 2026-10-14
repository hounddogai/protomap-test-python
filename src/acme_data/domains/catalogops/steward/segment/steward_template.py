"""Steward templates: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.review.certification_slot import (
    CertificationSlot,
    classify_certification_slot,
)
from acme_data.domains.catalogops.steward.entry.steward_cycle import StewardCycle
from acme_data.domains.catalogops.steward.entry.steward_entry import steward_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StewardTemplateStatus(StrEnum):
    """Where a steward template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardTemplate:
    """A steward template. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    owner_id: str
    capacity: int
    status: StewardTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardTemplateStatus) -> bool:
        match self.status:
            case StewardTemplateStatus.PROPOSED:
                match next_:
                    case StewardTemplateStatus.REJECTED:
                        return True
                return False
            case StewardTemplateStatus.APPROVED:
                match next_:
                    case StewardTemplateStatus.REJECTED | StewardTemplateStatus.WITHDRAWN:
                        return True
                return False
            case StewardTemplateStatus.REJECTED:
                return next_ == StewardTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: StewardTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_volume(self) -> float:
        return round(self.minimum - float(self.capacity), 2)

    def copy(self) -> StewardTemplate:
        return StewardTemplate(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            owner_id=self.owner_id,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_template(code: str, name: str) -> StewardTemplate:
    """Starts a steward template in status proposed."""
    return StewardTemplate(
        code=code,
        name=name,
        minimum=0.0,
        owner_id="",
        capacity=0,
        status=StewardTemplateStatus.PROPOSED,
    )


class StewardTemplateRule(Protocol):
    """A rule a steward template must pass. Check returns its problems, or none."""

    def check(self, item: StewardTemplate) -> list[str]: ...


@dataclass
class StewardTemplateCapacityRangeRule:
    min: int
    max: int

    def check(self, item: StewardTemplate) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class StewardTemplateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StewardTemplate) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class StewardTemplateCodePrefixRule:
    prefix: str

    def check(self, item: StewardTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardTemplateRequiredOwnerIdRule:
    message: str

    def check(self, item: StewardTemplate) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardTemplateValidator:
    """Runs every rule of a steward template."""

    rules: list[StewardTemplateRule]

    def validate(self, item: StewardTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_template_validator() -> StewardTemplateValidator:
    return StewardTemplateValidator(
        rules=[StewardTemplateCapacityRangeRule(min=86400, max=86400), StewardTemplateMinimumRangeRule(min=3.6, max=4734.6), StewardTemplateCodePrefixRule(prefix="Q"), StewardTemplateRequiredOwnerIdRule(message="steward template needs this field")],
    )


class StewardTemplateStore(Protocol):
    """Keeps steward templates by code."""

    def find(self, code: str) -> StewardTemplate | None: ...

    def save(self, item: StewardTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardTemplate]: ...


@dataclass
class MemoryStewardTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardTemplate]
    order: list[str]

    def find(self, code: str) -> StewardTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardTemplate) -> None:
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

    def list(self) -> list[StewardTemplate]:
        out: list[StewardTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_template_store() -> StewardTemplateStore:
    return MemoryStewardTemplateStore(items={}, order=[])


@dataclass
class CachedStewardTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardTemplateStore
    entries: dict[str, StewardTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardTemplate]:
        return self.inner.list()


def new_cached_steward_template_store(
    inner: MemoryStewardTemplateStore,
    ttl: int,
    clock: Clock,
) -> StewardTemplateStore:
    return CachedStewardTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardTemplateQuery:
    """Selects steward templates. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardTemplate]) -> list[StewardTemplate]:
        matched: list[StewardTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_templates(store: StewardTemplateStore, query: StewardTemplateQuery) -> list[StewardTemplate]:
    return query.apply(store.list())


class StewardTemplateFactor(Protocol):
    """One step of the steward template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardTemplate, value: float) -> float: ...


@dataclass
class PercentStewardTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStewardTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardTemplateEngine:
    """Runs the steward template steps in order and keeps a trace of each."""

    steps: list[StewardTemplateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardTemplate) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_template_engine() -> StewardTemplateEngine:
    return StewardTemplateEngine(
        steps=[PercentStewardTemplateAdjuster(percent=-14.9), TieredStewardTemplateAdjuster(bounds=[1671.0, 3117.0, 9025.0], rates=[0.8, 0.81, 0.94]), MinimumStewardTemplateAdjuster(minimum=39.2)],
        trace=[],
        floor=2.5,
        ceiling=74639.2,
    )


@dataclass
class StewardTemplateView:
    """How screens and exports show a steward template."""

    code: str
    name_text: str
    minimum_text: str
    owner_id: str
    capacity: str
    status_label: str


def to_steward_template_view(item: StewardTemplate) -> StewardTemplateView:
    return StewardTemplateView(
        code=item.code,
        name_text=truncate(item.name, 80),
        minimum_text=format(item.minimum, ".2f"),
        owner_id=item.owner_id,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_steward_template_views(items: list[StewardTemplate]) -> list[StewardTemplateView]:
    views: list[StewardTemplateView] = []
    for item in items:
        views.append(to_steward_template_view(item))
    return views


def sum_steward_template_view(view: StewardTemplateView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_capacity = int(view.capacity)
    return parsed_minimum + float(parsed_capacity)


def steward_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def steward_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_certification_slots_for_template(items: list[CertificationSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_steward_templates_from_slot(items: list[CertificationSlot]) -> list[StewardTemplate]:
    out: list[StewardTemplate] = []
    for item in items:
        derived = new_steward_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_steward_template(item: StewardTemplate) -> str:
    return classify_certification_slot(item.adjusted_volume())


def summarize_steward_cycles_for_template(items: list[StewardCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_steward_templates_from_cycle(items: list[StewardCycle]) -> list[StewardTemplate]:
    out: list[StewardTemplate] = []
    for item in items:
        derived = new_steward_template(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_steward_template(item: StewardTemplate) -> float:
    return steward_entry_weight(9, True)
