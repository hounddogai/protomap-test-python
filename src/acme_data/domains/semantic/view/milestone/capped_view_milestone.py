"""Capped view milestones: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.threshold.lenient_dimension_notice import lenient_dimension_notice_weight
from acme_data.domains.semantic.dimension.threshold.primary_dimension_threshold import PrimaryDimensionThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CappedViewMilestoneStatus(StrEnum):
    """Where a capped view milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedViewMilestone:
    """A capped view milestone as the view team keeps it."""

    code: str
    name: str
    floor_value: float
    country: str
    model_id: str
    starts_at: int
    column: str
    status: CappedViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedViewMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedViewMilestoneStatus) -> bool:
        match self.status:
            case CappedViewMilestoneStatus.DRAFT:
                return next_ == CappedViewMilestoneStatus.ACTIVE or next_ == CappedViewMilestoneStatus.CLOSED
            case CappedViewMilestoneStatus.PENDING:
                return next_ == CappedViewMilestoneStatus.CLOSED
            case CappedViewMilestoneStatus.ACTIVE:
                return next_ == CappedViewMilestoneStatus.SUSPENDED
            case CappedViewMilestoneStatus.SUSPENDED:
                match next_:
                    case CappedViewMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'capped view milestone'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.floor_value + float(self.starts_at), 2)

    def copy(self) -> CappedViewMilestone:
        return CappedViewMilestone(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            country=self.country,
            model_id=self.model_id,
            starts_at=self.starts_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_view_milestone(code: str, name: str) -> CappedViewMilestone:
    """Starts a capped view milestone in status draft."""
    return CappedViewMilestone(
        code=code,
        name=name,
        floor_value=0.0,
        country="",
        model_id="",
        starts_at=0,
        column="",
        status=CappedViewMilestoneStatus.DRAFT,
    )


class CappedViewMilestoneRule(Protocol):
    """A rule a capped view milestone must pass. Check returns its problems, or none."""

    def check(self, item: CappedViewMilestone) -> list[str]: ...


@dataclass
class CappedViewMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: CappedViewMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedViewMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedViewMilestone) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedViewMilestoneRequiredCountryRule:
    message: str

    def check(self, item: CappedViewMilestone) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedViewMilestoneNameLengthRule:
    max_length: int

    def check(self, item: CappedViewMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedViewMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: CappedViewMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedViewMilestoneFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CappedViewMilestone) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedViewMilestoneValidator:
    """Runs every rule of a capped view milestone."""

    rules: list[CappedViewMilestoneRule]

    def validate(self, item: CappedViewMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedViewMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedViewMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_view_milestone_validator() -> CappedViewMilestoneValidator:
    return CappedViewMilestoneValidator(
        rules=[CappedViewMilestoneCodeLengthRule(max_length=120), CappedViewMilestoneStartsAtRangeRule(min=86400, max=86400), CappedViewMilestoneRequiredCountryRule(message="capped view milestone needs this field"), CappedViewMilestoneNameLengthRule(max_length=86400), CappedViewMilestoneCodePrefixRule(prefix="X"), CappedViewMilestoneFloorValueRangeRule(min=1.1, max=2935.2)],
    )


class CappedViewMilestoneStore(Protocol):
    """Keeps capped view milestones by code."""

    def find(self, code: str) -> CappedViewMilestone | None: ...

    def save(self, item: CappedViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedViewMilestone]: ...


@dataclass
class MemoryCappedViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedViewMilestone]
    order: list[str]

    def find(self, code: str) -> CappedViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedViewMilestone) -> None:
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

    def list(self) -> list[CappedViewMilestone]:
        out: list[CappedViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_view_milestone_store() -> CappedViewMilestoneStore:
    return MemoryCappedViewMilestoneStore(items={}, order=[])


@dataclass
class CachedCappedViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedViewMilestoneStore
    entries: dict[str, CappedViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedViewMilestone]:
        return self.inner.list()


def new_cached_capped_view_milestone_store(
    inner: MemoryCappedViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CappedViewMilestoneStore:
    return CachedCappedViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedViewMilestoneQuery:
    """Selects capped view milestones. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedViewMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedViewMilestone]) -> list[CappedViewMilestone]:
        matched: list[CappedViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_view_milestones(
    store: CappedViewMilestoneStore,
    query: CappedViewMilestoneQuery,
) -> list[CappedViewMilestone]:
    return query.apply(store.list())


class CappedViewMilestoneModifier(Protocol):
    """One step of the capped view milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedViewMilestone, value: float) -> float: ...


@dataclass
class RoundingCappedViewMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedViewMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryCappedViewMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CappedViewMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedViewMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedViewMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedViewMilestoneEngine:
    """Runs the capped view milestone steps in order and keeps a trace of each."""

    steps: list[CappedViewMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedViewMilestone) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedViewMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_view_milestone_engine() -> CappedViewMilestoneEngine:
    return CappedViewMilestoneEngine(
        steps=[RoundingCappedViewMilestoneAdjuster(step=0.25), CountryCappedViewMilestoneAdjuster(factors={"online": 0.93}), MinimumCappedViewMilestoneAdjuster(minimum=48.9)],
        trace=[],
        floor=4.7,
        ceiling=98775.2,
    )


@dataclass
class CappedViewMilestoneView:
    """How screens and exports show a capped view milestone."""

    code_text: str
    name: str
    floor_value_text: str
    country_text: str
    model_id: str
    starts_at: str
    column: str
    status_label: str


def to_capped_view_milestone_view(item: CappedViewMilestone) -> CappedViewMilestoneView:
    return CappedViewMilestoneView(
        code_text=item.code,
        name=item.name,
        floor_value_text=format(item.floor_value, ".2f"),
        country_text=item.country,
        model_id=truncate(item.model_id, 80),
        starts_at=str(item.starts_at),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_capped_view_milestone_views(items: list[CappedViewMilestone]) -> list[CappedViewMilestoneView]:
    views: list[CappedViewMilestoneView] = []
    for item in items:
        views.append(to_capped_view_milestone_view(item))
    return views


def sum_capped_view_milestone_view(view: CappedViewMilestoneView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_floor_value + float(parsed_starts_at)


@dataclass
class CappedViewMilestoneCoordinator:
    """Moves capped view milestones through their life cycle and keeps a journal of what it did."""

    store: CappedViewMilestoneStore
    validator: CappedViewMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: CappedViewMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped view milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedViewMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped view milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedViewMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped view milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_view_milestone_coordinator(
    store: CappedViewMilestoneStore,
    clock: Clock,
) -> CappedViewMilestoneCoordinator:
    return CappedViewMilestoneCoordinator(
        store=store,
        validator=default_capped_view_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_view_milestone_engine(),
    )


def capped_view_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_view_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65541.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65541.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_view_milestone(score: float) -> str:
    """Names the band a capped view milestone score falls in."""
    if score < 39.8:
        return "minimal"
    if score < 61.6:
        return "ok"
    return "low"


def merge_capped_view_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_dimension_thresholds_for_milestone(
    items: list[PrimaryDimensionThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_capped_view_milestones_from_threshold(
    items: list[PrimaryDimensionThreshold],
) -> list[CappedViewMilestone]:
    out: list[CappedViewMilestone] = []
    for item in items:
        derived = new_capped_view_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_capped_view_milestone(item: CappedViewMilestone) -> float:
    return lenient_dimension_notice_weight(1, True)
