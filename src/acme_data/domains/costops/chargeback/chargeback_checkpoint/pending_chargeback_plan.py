"""Pending chargeback plans: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PendingChargebackPlanStatus(StrEnum):
    """Where a pending chargeback plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingChargebackPlan:
    """One pending chargeback plan, with what the planners need to act on it."""

    code: str
    title: str
    starts_at: int
    notes: str
    active: bool
    status: PendingChargebackPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackPlanStatus) -> bool:
        match self.status:
            case PendingChargebackPlanStatus.OPEN:
                match next_:
                    case PendingChargebackPlanStatus.REOPENED:
                        return True
                return False
            case PendingChargebackPlanStatus.IN_REVIEW:
                return next_ == PendingChargebackPlanStatus.RESOLVED
            case PendingChargebackPlanStatus.RESOLVED:
                match next_:
                    case PendingChargebackPlanStatus.REOPENED | PendingChargebackPlanStatus.ARCHIVED:
                        return True
                return False
            case PendingChargebackPlanStatus.REOPENED:
                match next_:
                    case PendingChargebackPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingChargebackPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> PendingChargebackPlan:
        return PendingChargebackPlan(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            notes=self.notes,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_chargeback_plan(code: str, title: str) -> PendingChargebackPlan:
    """Starts a pending chargeback plan in status open."""
    return PendingChargebackPlan(
        code=code,
        title=title,
        starts_at=0,
        notes="",
        active=False,
        status=PendingChargebackPlanStatus.OPEN,
    )


class PendingChargebackPlanRule(Protocol):
    """A rule a pending chargeback plan must pass. Check returns its problems, or none."""

    def check(self, item: PendingChargebackPlan) -> list[str]: ...


@dataclass
class PendingChargebackPlanNotesLengthRule:
    max_length: int

    def check(self, item: PendingChargebackPlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackPlanStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingChargebackPlan) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PendingChargebackPlanAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingChargebackPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class PendingChargebackPlanTitleLengthRule:
    max_length: int

    def check(self, item: PendingChargebackPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackPlanValidator:
    """Runs every rule of a pending chargeback plan."""

    rules: list[PendingChargebackPlanRule]

    def validate(self, item: PendingChargebackPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingChargebackPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingChargebackPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_chargeback_plan_validator() -> PendingChargebackPlanValidator:
    return PendingChargebackPlanValidator(
        rules=[PendingChargebackPlanNotesLengthRule(max_length=255), PendingChargebackPlanStartsAtRangeRule(min=32, max=1000), PendingChargebackPlanAllowedTitleRule(allowed=[]), PendingChargebackPlanTitleLengthRule(max_length=86400)],
    )


class PendingChargebackPlanStore(Protocol):
    """Keeps pending chargeback plans by code."""

    def find(self, code: str) -> PendingChargebackPlan | None: ...

    def save(self, item: PendingChargebackPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingChargebackPlan]: ...


@dataclass
class MemoryPendingChargebackPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingChargebackPlan]
    order: list[str]

    def find(self, code: str) -> PendingChargebackPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingChargebackPlan) -> None:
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

    def list(self) -> list[PendingChargebackPlan]:
        out: list[PendingChargebackPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_chargeback_plan_store() -> PendingChargebackPlanStore:
    return MemoryPendingChargebackPlanStore(items={}, order=[])


@dataclass
class CachedPendingChargebackPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingChargebackPlanStore
    entries: dict[str, PendingChargebackPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingChargebackPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingChargebackPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingChargebackPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingChargebackPlan]:
        return self.inner.list()


def new_cached_pending_chargeback_plan_store(
    inner: MemoryPendingChargebackPlanStore,
    ttl: int,
    clock: Clock,
) -> PendingChargebackPlanStore:
    return CachedPendingChargebackPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingChargebackPlanQuery:
    """Selects pending chargeback plans. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingChargebackPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingChargebackPlan]) -> list[PendingChargebackPlan]:
        matched: list[PendingChargebackPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_chargeback_plans(
    store: PendingChargebackPlanStore,
    query: PendingChargebackPlanQuery,
) -> list[PendingChargebackPlan]:
    return query.apply(store.list())


class PendingChargebackPlanAdjuster(Protocol):
    """One step of the pending chargeback plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingChargebackPlan, value: float) -> float: ...


@dataclass
class TitlePendingChargebackPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingChargebackPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingChargebackPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingChargebackPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingChargebackPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingChargebackPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingChargebackPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingChargebackPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingChargebackPlanStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: PendingChargebackPlan, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class FlaggedPendingChargebackPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingChargebackPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingChargebackPlanEngine:
    """Runs the pending chargeback plan steps in order and keeps a trace of each."""

    steps: list[PendingChargebackPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingChargebackPlan) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingChargebackPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_chargeback_plan_engine(flags: Registry) -> PendingChargebackPlanEngine:
    return PendingChargebackPlanEngine(
        steps=[TitlePendingChargebackPlanAdjuster(factors={"online": 0.97}), TieredPendingChargebackPlanAdjuster(bounds=[4744.0, 5780.0, 6254.0], rates=[0.85, 1.01, 1.13]), RoundingPendingChargebackPlanAdjuster(step=0.05), PercentPendingChargebackPlanAdjuster(percent=-5.2), PendingChargebackPlanStartsAtOffsetAdjuster(weight=0.28), FlaggedPendingChargebackPlanAdjuster(flags=flags, flag="pending-chargeback-plan-legacy", percent=-4.9)],
        trace=[],
        floor=4.3,
        ceiling=23248.7,
    )


@dataclass
class PendingChargebackPlanService:
    """Moves pending chargeback plans through their life cycle and keeps a journal of what it did."""

    store: PendingChargebackPlanStore
    validator: PendingChargebackPlanValidator
    clock: Clock
    journal: list[str]
    engine: PendingChargebackPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingChargebackPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingChargebackPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending chargeback plan {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_chargeback_plan_service(
    store: PendingChargebackPlanStore,
    clock: Clock,
    flags: Registry,
) -> PendingChargebackPlanService:
    return PendingChargebackPlanService(
        store=store,
        validator=default_pending_chargeback_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_chargeback_plan_engine(flags),
    )


def pending_chargeback_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def pending_chargeback_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_chargeback_plan_code(code: str) -> str:
    """Puts a pending chargeback plan code in its canonical PCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCP-"):
        return clean
    return f"PCP-{clean.replace(' ', '-')}"
