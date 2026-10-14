"""Fallback profile audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackProfileAuditStatus(StrEnum):
    """Where a fallback profile audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackProfileAudit:
    """A fallback profile audit as the profile team keeps it."""

    code: str
    title: str
    pinned: bool
    description: str
    segment: str
    owner_team: str
    quantity: int
    active: bool
    status: FallbackProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackProfileAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackProfileAuditStatus) -> bool:
        match self.status:
            case FallbackProfileAuditStatus.CREATED:
                return next_ == FallbackProfileAuditStatus.VALIDATED
            case FallbackProfileAuditStatus.VALIDATED:
                match next_:
                    case FallbackProfileAuditStatus.RETIRED:
                        return True
                return False
            case FallbackProfileAuditStatus.PUBLISHED:
                match next_:
                    case FallbackProfileAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> FallbackProfileAudit:
        return FallbackProfileAudit(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            description=self.description,
            segment=self.segment,
            owner_team=self.owner_team,
            quantity=self.quantity,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_profile_audit(code: str, title: str) -> FallbackProfileAudit:
    """Starts a fallback profile audit in status created."""
    return FallbackProfileAudit(
        code=code,
        title=title,
        pinned=False,
        description="",
        segment="",
        owner_team="",
        quantity=0,
        active=False,
        status=FallbackProfileAuditStatus.CREATED,
    )


class FallbackProfileAuditRule(Protocol):
    """A rule a fallback profile audit must pass. Check returns its problems, or none."""

    def check(self, item: FallbackProfileAudit) -> list[str]: ...


@dataclass
class FallbackProfileAuditSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackProfileAudit) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackProfileAuditQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackProfileAudit) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class FallbackProfileAuditAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: FallbackProfileAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is duplicated"]
        return []


@dataclass
class FallbackProfileAuditPinnedGuardRule:
    limit: int

    def check(self, item: FallbackProfileAudit) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FallbackProfileAuditValidator:
    """Runs every rule of a fallback profile audit."""

    rules: list[FallbackProfileAuditRule]

    def validate(self, item: FallbackProfileAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackProfileAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackProfileAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_profile_audit_validator() -> FallbackProfileAuditValidator:
    return FallbackProfileAuditValidator(
        rules=[FallbackProfileAuditSegmentLengthRule(max_length=80), FallbackProfileAuditQuantityRangeRule(min=32, max=32), FallbackProfileAuditAllowedDescriptionRule(allowed=["fallback", "tiered"]), FallbackProfileAuditPinnedGuardRule(limit=1000)],
    )


class FallbackProfileAuditStore(Protocol):
    """Keeps fallback profile audits by code."""

    def find(self, code: str) -> FallbackProfileAudit | None: ...

    def save(self, item: FallbackProfileAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackProfileAudit]: ...


@dataclass
class MemoryFallbackProfileAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackProfileAudit]
    order: list[str]

    def find(self, code: str) -> FallbackProfileAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackProfileAudit) -> None:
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

    def list(self) -> list[FallbackProfileAudit]:
        out: list[FallbackProfileAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_profile_audit_store() -> FallbackProfileAuditStore:
    return MemoryFallbackProfileAuditStore(items={}, order=[])


@dataclass
class CachedFallbackProfileAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackProfileAuditStore
    entries: dict[str, FallbackProfileAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackProfileAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackProfileAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackProfileAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackProfileAudit]:
        return self.inner.list()


def new_cached_fallback_profile_audit_store(
    inner: MemoryFallbackProfileAuditStore,
    ttl: int,
    clock: Clock,
) -> FallbackProfileAuditStore:
    return CachedFallbackProfileAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackProfileAuditQuery:
    """Selects fallback profile audits. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackProfileAudit) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackProfileAudit]) -> list[FallbackProfileAudit]:
        matched: list[FallbackProfileAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_profile_audits(
    store: FallbackProfileAuditStore,
    query: FallbackProfileAuditQuery,
) -> list[FallbackProfileAudit]:
    return query.apply(store.list())


class FallbackProfileAuditAdjuster(Protocol):
    """One step of the fallback profile audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackProfileAudit, value: float) -> float: ...


@dataclass
class SegmentFallbackProfileAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackProfileAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackProfileAuditQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: FallbackProfileAudit, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredFallbackProfileAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackProfileAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackProfileAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackProfileAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFallbackProfileAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackProfileAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackProfileAuditEngine:
    """Runs the fallback profile audit steps in order and keeps a trace of each."""

    steps: list[FallbackProfileAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackProfileAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackProfileAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_profile_audit_engine() -> FallbackProfileAuditEngine:
    return FallbackProfileAuditEngine(
        steps=[SegmentFallbackProfileAuditAdjuster(factors={"west": 1.08, "north": 1.16}), FallbackProfileAuditQuantityOffsetAdjuster(weight=0.53), TieredFallbackProfileAuditAdjuster(bounds=[6112.0, 7173.0, 7380.0, 8818.0], rates=[1.17, 1.08, 0.86, 1.08]), RoundingFallbackProfileAuditAdjuster(step=0.1), CapFallbackProfileAuditAdjuster(cap=7010.0)],
        trace=[],
        floor=3.3,
        ceiling=39819.2,
    )


@dataclass
class FallbackProfileAuditView:
    """How screens and exports show a fallback profile audit."""

    code: str
    title: str
    pinned: str
    description: str
    segment: str
    owner_team_text: str
    quantity: str
    active_text: str
    status_label: str


def to_fallback_profile_audit_view(item: FallbackProfileAudit) -> FallbackProfileAuditView:
    return FallbackProfileAuditView(
        code=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        description=item.description,
        segment=item.segment,
        owner_team_text=item.owner_team,
        quantity=str(item.quantity),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_profile_audit_views(items: list[FallbackProfileAudit]) -> list[FallbackProfileAuditView]:
    views: list[FallbackProfileAuditView] = []
    for item in items:
        views.append(to_fallback_profile_audit_view(item))
    return views


def sum_fallback_profile_audit_view(view: FallbackProfileAuditView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class FallbackProfileAuditWorkflow:
    """Moves fallback profile audits through their life cycle and keeps a journal of what it did."""

    store: FallbackProfileAuditStore
    validator: FallbackProfileAuditValidator
    clock: Clock
    journal: list[str]
    engine: FallbackProfileAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackProfileAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackProfileAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile audit {code} not found")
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


def new_fallback_profile_audit_workflow(
    store: FallbackProfileAuditStore,
    clock: Clock,
) -> FallbackProfileAuditWorkflow:
    return FallbackProfileAuditWorkflow(
        store=store,
        validator=default_fallback_profile_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_profile_audit_engine(),
    )


def fallback_profile_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def fallback_profile_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2365.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2365.0:
            break
        spent += amount
        accepted += 1
    return accepted
