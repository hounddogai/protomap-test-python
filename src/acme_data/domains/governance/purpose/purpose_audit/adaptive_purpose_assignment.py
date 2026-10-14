"""Adaptive purpose assignments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptivePurposeAssignmentStatus(StrEnum):
    """Where a adaptive purpose assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptivePurposeAssignment:
    """A adaptive purpose assignment as the purpose team keeps it."""

    code: str
    label: str
    active: bool
    feature_name: str
    country: str
    timezone: str
    contact_email: str
    region: str
    name: str
    score: float
    status: AdaptivePurposeAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePurposeAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptivePurposeAssignmentStatus) -> bool:
        match self.status:
            case AdaptivePurposeAssignmentStatus.PROPOSED:
                match next_:
                    case AdaptivePurposeAssignmentStatus.APPROVED | AdaptivePurposeAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case AdaptivePurposeAssignmentStatus.APPROVED:
                return next_ == AdaptivePurposeAssignmentStatus.REJECTED
            case AdaptivePurposeAssignmentStatus.REJECTED:
                match next_:
                    case AdaptivePurposeAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptivePurposeAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive purpose assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AdaptivePurposeAssignment:
        return AdaptivePurposeAssignment(
            code=self.code,
            label=self.label,
            active=self.active,
            feature_name=self.feature_name,
            country=self.country,
            timezone=self.timezone,
            contact_email=self.contact_email,
            region=self.region,
            name=self.name,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_purpose_assignment(code: str, label: str) -> AdaptivePurposeAssignment:
    """Starts a adaptive purpose assignment in status proposed."""
    return AdaptivePurposeAssignment(
        code=code,
        label=label,
        active=False,
        feature_name="",
        country="",
        timezone="",
        contact_email="",
        region="",
        name="",
        score=0.0,
        status=AdaptivePurposeAssignmentStatus.PROPOSED,
    )


class AdaptivePurposeAssignmentRule(Protocol):
    """A rule a adaptive purpose assignment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePurposeAssignment) -> list[str]: ...


@dataclass
class AdaptivePurposeAssignmentRequiredFeatureNameRule:
    message: str

    def check(self, item: AdaptivePurposeAssignment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePurposeAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: AdaptivePurposeAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePurposeAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: AdaptivePurposeAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePurposeAssignmentValidator:
    """Runs every rule of a adaptive purpose assignment."""

    rules: list[AdaptivePurposeAssignmentRule]

    def validate(self, item: AdaptivePurposeAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptivePurposeAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePurposeAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_purpose_assignment_validator() -> AdaptivePurposeAssignmentValidator:
    return AdaptivePurposeAssignmentValidator(
        rules=[AdaptivePurposeAssignmentRequiredFeatureNameRule(message="adaptive purpose assignment needs this field"), AdaptivePurposeAssignmentLabelLengthRule(max_length=64), AdaptivePurposeAssignmentCodeLengthRule(max_length=1000)],
    )


class AdaptivePurposeAssignmentStore(Protocol):
    """Keeps adaptive purpose assignments by code."""

    def find(self, code: str) -> AdaptivePurposeAssignment | None: ...

    def save(self, item: AdaptivePurposeAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptivePurposeAssignment]: ...


@dataclass
class MemoryAdaptivePurposeAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptivePurposeAssignment]
    order: list[str]

    def find(self, code: str) -> AdaptivePurposeAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptivePurposeAssignment) -> None:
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

    def list(self) -> list[AdaptivePurposeAssignment]:
        out: list[AdaptivePurposeAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_purpose_assignment_store() -> AdaptivePurposeAssignmentStore:
    return MemoryAdaptivePurposeAssignmentStore(items={}, order=[])


@dataclass
class CachedAdaptivePurposeAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptivePurposeAssignmentStore
    entries: dict[str, AdaptivePurposeAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptivePurposeAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptivePurposeAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptivePurposeAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptivePurposeAssignment]:
        return self.inner.list()


def new_cached_adaptive_purpose_assignment_store(
    inner: MemoryAdaptivePurposeAssignmentStore,
    ttl: int,
    clock: Clock,
) -> AdaptivePurposeAssignmentStore:
    return CachedAdaptivePurposeAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptivePurposeAssignmentQuery:
    """Selects adaptive purpose assignments. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptivePurposeAssignment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptivePurposeAssignment]) -> list[AdaptivePurposeAssignment]:
        matched: list[AdaptivePurposeAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_purpose_assignments(
    store: AdaptivePurposeAssignmentStore,
    query: AdaptivePurposeAssignmentQuery,
) -> list[AdaptivePurposeAssignment]:
    return query.apply(store.list())


class AdaptivePurposeAssignmentStep(Protocol):
    """One step of the adaptive purpose assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptivePurposeAssignment, value: float) -> float: ...


@dataclass
class FlaggedAdaptivePurposeAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptivePurposeAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptivePurposeAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptivePurposeAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryAdaptivePurposeAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AdaptivePurposeAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptivePurposeAssignmentEngine:
    """Runs the adaptive purpose assignment steps in order and keeps a trace of each."""

    steps: list[AdaptivePurposeAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptivePurposeAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptivePurposeAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_purpose_assignment_engine(flags: Registry) -> AdaptivePurposeAssignmentEngine:
    return AdaptivePurposeAssignmentEngine(
        steps=[FlaggedAdaptivePurposeAssignmentAdjuster(flags=flags, flag="adaptive-purpose-assignment-global", percent=2.4), TieredAdaptivePurposeAssignmentAdjuster(bounds=[3405.0, 5957.0], rates=[1.05, 0.99]), CountryAdaptivePurposeAssignmentAdjuster(factors={"retail": 1.33, "north": 1.28})],
        trace=[],
        floor=1.2,
        ceiling=19349.5,
    )


@dataclass
class AdaptivePurposeAssignmentView:
    """How screens and exports show a adaptive purpose assignment."""

    code: str
    label: str
    active_text: str
    feature_name: str
    country: str
    timezone: str
    contact_email: str
    region_text: str
    name: str
    score: str
    status_label: str


def to_adaptive_purpose_assignment_view(item: AdaptivePurposeAssignment) -> AdaptivePurposeAssignmentView:
    return AdaptivePurposeAssignmentView(
        code=item.code,
        label=item.label,
        active_text=f"{item.active}",
        feature_name=truncate(item.feature_name, 120),
        country=truncate(item.country, 120),
        timezone=truncate(item.timezone, 120),
        contact_email=truncate(item.contact_email, 64),
        region_text=item.region,
        name=truncate(item.name, 80),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_purpose_assignment_views(
    items: list[AdaptivePurposeAssignment],
) -> list[AdaptivePurposeAssignmentView]:
    views: list[AdaptivePurposeAssignmentView] = []
    for item in items:
        views.append(to_adaptive_purpose_assignment_view(item))
    return views


def sum_adaptive_purpose_assignment_view(view: AdaptivePurposeAssignmentView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class AdaptivePurposeAssignmentManager:
    """Moves adaptive purpose assignments through their life cycle and keeps a journal of what it did."""

    store: AdaptivePurposeAssignmentStore
    validator: AdaptivePurposeAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: AdaptivePurposeAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive purpose assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptivePurposeAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive purpose assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptivePurposeAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive purpose assignment {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_purpose_assignment_manager(
    store: AdaptivePurposeAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> AdaptivePurposeAssignmentManager:
    return AdaptivePurposeAssignmentManager(
        store=store,
        validator=default_adaptive_purpose_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_purpose_assignment_engine(flags),
    )


def merge_adaptive_purpose_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_purpose_assignment(score: float) -> str:
    """Names the band a adaptive purpose assignment score falls in."""
    if score < 14.4:
        return "critical"
    if score < 69.4:
        return "ok"
    if score < 85.1:
        return "low"
    return "elevated"


def adaptive_purpose_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97318.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97318.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_purpose_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
