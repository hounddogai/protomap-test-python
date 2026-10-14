"""Weighted budget notices: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class WeightedBudgetNoticeStatus(StrEnum):
    """Where a weighted budget notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedBudgetNotice:
    """The record of a weighted budget notice and its current status."""

    code: str
    label: str
    ends_at: int
    created_at: int
    summary: str
    pinned: bool
    limit: int
    score: float
    capacity: int
    unit: str
    schema_version: int
    status: WeightedBudgetNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBudgetNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedBudgetNoticeStatus) -> bool:
        match self.status:
            case WeightedBudgetNoticeStatus.PROPOSED:
                return next_ == WeightedBudgetNoticeStatus.REJECTED or next_ == WeightedBudgetNoticeStatus.WITHDRAWN
            case WeightedBudgetNoticeStatus.APPROVED:
                return next_ == WeightedBudgetNoticeStatus.REJECTED
            case WeightedBudgetNoticeStatus.REJECTED:
                match next_:
                    case WeightedBudgetNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedBudgetNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted budget notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.capacity) - float(self.ends_at), 2)

    def copy(self) -> WeightedBudgetNotice:
        return WeightedBudgetNotice(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            created_at=self.created_at,
            summary=self.summary,
            pinned=self.pinned,
            limit=self.limit,
            score=self.score,
            capacity=self.capacity,
            unit=self.unit,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_budget_notice(code: str, label: str) -> WeightedBudgetNotice:
    """Starts a weighted budget notice in status proposed."""
    return WeightedBudgetNotice(
        code=code,
        label=label,
        ends_at=0,
        created_at=0,
        summary="",
        pinned=False,
        limit=0,
        score=0.0,
        capacity=0,
        unit="",
        schema_version=0,
        status=WeightedBudgetNoticeStatus.PROPOSED,
    )


class WeightedBudgetNoticeRule(Protocol):
    """A rule a weighted budget notice must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBudgetNotice) -> list[str]: ...


@dataclass
class WeightedBudgetNoticeUnitLengthRule:
    max_length: int

    def check(self, item: WeightedBudgetNotice) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBudgetNoticeRequiredUnitRule:
    message: str

    def check(self, item: WeightedBudgetNotice) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBudgetNoticeRequiredSummaryRule:
    message: str

    def check(self, item: WeightedBudgetNotice) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBudgetNoticeEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedBudgetNotice) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class WeightedBudgetNoticeRequiredLabelRule:
    message: str

    def check(self, item: WeightedBudgetNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBudgetNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedBudgetNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class WeightedBudgetNoticeValidator:
    """Runs every rule of a weighted budget notice."""

    rules: list[WeightedBudgetNoticeRule]

    def validate(self, item: WeightedBudgetNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedBudgetNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBudgetNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_budget_notice_validator() -> WeightedBudgetNoticeValidator:
    return WeightedBudgetNoticeValidator(
        rules=[WeightedBudgetNoticeUnitLengthRule(max_length=255), WeightedBudgetNoticeRequiredUnitRule(message="weighted budget notice needs this field"), WeightedBudgetNoticeRequiredSummaryRule(message="weighted budget notice needs this field"), WeightedBudgetNoticeEndsAtRangeRule(min=64, max=80), WeightedBudgetNoticeRequiredLabelRule(message="weighted budget notice needs an entry"), WeightedBudgetNoticeAllowedCodeRule(allowed=["fallback", "weighted"])],
    )


class WeightedBudgetNoticeStore(Protocol):
    """Keeps weighted budget notices by code."""

    def find(self, code: str) -> WeightedBudgetNotice | None: ...

    def save(self, item: WeightedBudgetNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedBudgetNotice]: ...


@dataclass
class MemoryWeightedBudgetNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedBudgetNotice]
    order: list[str]

    def find(self, code: str) -> WeightedBudgetNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedBudgetNotice) -> None:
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

    def list(self) -> list[WeightedBudgetNotice]:
        out: list[WeightedBudgetNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_budget_notice_store() -> WeightedBudgetNoticeStore:
    return MemoryWeightedBudgetNoticeStore(items={}, order=[])


@dataclass
class CachedWeightedBudgetNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedBudgetNoticeStore
    entries: dict[str, WeightedBudgetNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedBudgetNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedBudgetNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedBudgetNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedBudgetNotice]:
        return self.inner.list()


def new_cached_weighted_budget_notice_store(
    inner: MemoryWeightedBudgetNoticeStore,
    ttl: int,
    clock: Clock,
) -> WeightedBudgetNoticeStore:
    return CachedWeightedBudgetNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedBudgetNoticeQuery:
    """Selects weighted budget notices. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedBudgetNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedBudgetNotice]) -> list[WeightedBudgetNotice]:
        matched: list[WeightedBudgetNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_budget_notices(
    store: WeightedBudgetNoticeStore,
    query: WeightedBudgetNoticeQuery,
) -> list[WeightedBudgetNotice]:
    return query.apply(store.list())


class WeightedBudgetNoticeFactor(Protocol):
    """One step of the weighted budget notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedBudgetNotice, value: float) -> float: ...


@dataclass
class UnitWeightedBudgetNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedBudgetNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedBudgetNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedBudgetNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedBudgetNoticeCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: WeightedBudgetNotice, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TieredWeightedBudgetNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedBudgetNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedBudgetNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedBudgetNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedBudgetNoticeEngine:
    """Runs the weighted budget notice steps in order and keeps a trace of each."""

    steps: list[WeightedBudgetNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedBudgetNotice) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedBudgetNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_budget_notice_engine() -> WeightedBudgetNoticeEngine:
    return WeightedBudgetNoticeEngine(
        steps=[UnitWeightedBudgetNoticeAdjuster(factors={"retail": 0.75}), PercentWeightedBudgetNoticeAdjuster(percent=-15.6), WeightedBudgetNoticeCapacityOffsetAdjuster(weight=0.23), TieredWeightedBudgetNoticeAdjuster(bounds=[337.0, 7853.0, 8474.0], rates=[0.95, 0.88, 0.95]), MinimumWeightedBudgetNoticeAdjuster(minimum=49.9)],
        trace=[],
        floor=0.2,
        ceiling=76624.1,
    )


@dataclass
class WeightedBudgetNoticeView:
    """How screens and exports show a weighted budget notice."""

    code: str
    label: str
    ends_at: str
    created_at: str
    summary: str
    pinned: str
    limit_text: str
    score: str
    capacity: str
    unit: str
    schema_version: str
    status_label: str


def to_weighted_budget_notice_view(item: WeightedBudgetNotice) -> WeightedBudgetNoticeView:
    return WeightedBudgetNoticeView(
        code=item.code,
        label=truncate(item.label, 80),
        ends_at=str(item.ends_at),
        created_at=str(item.created_at),
        summary=item.summary,
        pinned=f"{item.pinned}",
        limit_text=str(item.limit),
        score=format(item.score, ".2f"),
        capacity=str(item.capacity),
        unit=item.unit,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_budget_notice_views(items: list[WeightedBudgetNotice]) -> list[WeightedBudgetNoticeView]:
    views: list[WeightedBudgetNoticeView] = []
    for item in items:
        views.append(to_weighted_budget_notice_view(item))
    return views


def sum_weighted_budget_notice_view(view: WeightedBudgetNoticeView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_created_at = int(view.created_at)
    parsed_limit = int(view.limit_text)
    return float(parsed_ends_at) + float(parsed_created_at) + float(parsed_limit)


@dataclass
class WeightedBudgetNoticeWorkflow:
    """Moves weighted budget notices through their life cycle and keeps a journal of what it did."""

    store: WeightedBudgetNoticeStore
    validator: WeightedBudgetNoticeValidator
    clock: Clock
    journal: list[str]
    engine: WeightedBudgetNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted budget notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedBudgetNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted budget notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedBudgetNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted budget notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_budget_notice_workflow(
    store: WeightedBudgetNoticeStore,
    clock: Clock,
) -> WeightedBudgetNoticeWorkflow:
    return WeightedBudgetNoticeWorkflow(
        store=store,
        validator=default_weighted_budget_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_budget_notice_engine(),
    )


def weighted_budget_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65140.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65140.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_budget_notice(score: float) -> str:
    """Names the band a weighted budget notice score falls in."""
    if score < 7.4:
        return "watch"
    if score < 23.3:
        return "elevated"
    if score < 42.7:
        return "critical"
    if score < 98.8:
        return "ok"
    return "high"
