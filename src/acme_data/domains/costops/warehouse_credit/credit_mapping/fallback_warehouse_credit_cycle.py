"""Fallback warehouse credit cycles: the record, its validation rules, stores, calculation, views, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.rule.default_chargeback_rule import default_chargeback_rule_bucket
from acme_data.domains.costops.chargeback.rule.regional_chargeback_target import RegionalChargebackTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackWarehouseCreditCycleStatus(StrEnum):
    """Where a fallback warehouse credit cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackWarehouseCreditCycle:
    """A fallback warehouse credit cycle. Its code is unique within a tenant."""

    code: str
    name: str
    score: float
    version: int
    owner_id: str
    archived: bool
    checksum: str
    cost: float
    segment: str
    channel: str
    timezone: str
    status: FallbackWarehouseCreditCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackWarehouseCreditCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackWarehouseCreditCycleStatus) -> bool:
        match self.status:
            case FallbackWarehouseCreditCycleStatus.PROPOSED:
                return next_ == FallbackWarehouseCreditCycleStatus.APPROVED or next_ == FallbackWarehouseCreditCycleStatus.WITHDRAWN
            case FallbackWarehouseCreditCycleStatus.APPROVED:
                match next_:
                    case FallbackWarehouseCreditCycleStatus.REJECTED | FallbackWarehouseCreditCycleStatus.WITHDRAWN:
                        return True
                return False
            case FallbackWarehouseCreditCycleStatus.REJECTED:
                return next_ == FallbackWarehouseCreditCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackWarehouseCreditCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback warehouse credit cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'fallback warehouse credit cycle'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.version) * self.cost, 2)

    def copy(self) -> FallbackWarehouseCreditCycle:
        return FallbackWarehouseCreditCycle(
            code=self.code,
            name=self.name,
            score=self.score,
            version=self.version,
            owner_id=self.owner_id,
            archived=self.archived,
            checksum=self.checksum,
            cost=self.cost,
            segment=self.segment,
            channel=self.channel,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_warehouse_credit_cycle(code: str, name: str) -> FallbackWarehouseCreditCycle:
    """Starts a fallback warehouse credit cycle in status proposed."""
    return FallbackWarehouseCreditCycle(
        code=code,
        name=name,
        score=0.0,
        version=0,
        owner_id="",
        archived=False,
        checksum="",
        cost=0.0,
        segment="",
        channel="",
        timezone="",
        status=FallbackWarehouseCreditCycleStatus.PROPOSED,
    )


class FallbackWarehouseCreditCycleRule(Protocol):
    """A rule a fallback warehouse credit cycle must pass. Check returns its problems, or none."""

    def check(self, item: FallbackWarehouseCreditCycle) -> list[str]: ...


@dataclass
class FallbackWarehouseCreditCycleRequiredOwnerIdRule:
    message: str

    def check(self, item: FallbackWarehouseCreditCycle) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackWarehouseCreditCycleAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: FallbackWarehouseCreditCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is below minimum"]
        return []


@dataclass
class FallbackWarehouseCreditCycleNameLengthRule:
    max_length: int

    def check(self, item: FallbackWarehouseCreditCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackWarehouseCreditCycleValidator:
    """Runs every rule of a fallback warehouse credit cycle."""

    rules: list[FallbackWarehouseCreditCycleRule]

    def validate(self, item: FallbackWarehouseCreditCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackWarehouseCreditCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackWarehouseCreditCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_warehouse_credit_cycle_validator() -> FallbackWarehouseCreditCycleValidator:
    return FallbackWarehouseCreditCycleValidator(
        rules=[FallbackWarehouseCreditCycleRequiredOwnerIdRule(message="fallback warehouse credit cycle needs an entry"), FallbackWarehouseCreditCycleAllowedTimezoneRule(allowed=["batched", "seasonal", "pending"]), FallbackWarehouseCreditCycleNameLengthRule(max_length=32)],
    )


class FallbackWarehouseCreditCycleStore(Protocol):
    """Keeps fallback warehouse credit cycles by code."""

    def find(self, code: str) -> FallbackWarehouseCreditCycle | None: ...

    def save(self, item: FallbackWarehouseCreditCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackWarehouseCreditCycle]: ...


@dataclass
class MemoryFallbackWarehouseCreditCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackWarehouseCreditCycle]
    order: list[str]

    def find(self, code: str) -> FallbackWarehouseCreditCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackWarehouseCreditCycle) -> None:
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

    def list(self) -> list[FallbackWarehouseCreditCycle]:
        out: list[FallbackWarehouseCreditCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_warehouse_credit_cycle_store() -> FallbackWarehouseCreditCycleStore:
    return MemoryFallbackWarehouseCreditCycleStore(items={}, order=[])


@dataclass
class CachedFallbackWarehouseCreditCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackWarehouseCreditCycleStore
    entries: dict[str, FallbackWarehouseCreditCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackWarehouseCreditCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackWarehouseCreditCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackWarehouseCreditCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackWarehouseCreditCycle]:
        return self.inner.list()


def new_cached_fallback_warehouse_credit_cycle_store(
    inner: MemoryFallbackWarehouseCreditCycleStore,
    ttl: int,
    clock: Clock,
) -> FallbackWarehouseCreditCycleStore:
    return CachedFallbackWarehouseCreditCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackWarehouseCreditCycleQuery:
    """Selects fallback warehouse credit cycles. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackWarehouseCreditCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackWarehouseCreditCycle]) -> list[FallbackWarehouseCreditCycle]:
        matched: list[FallbackWarehouseCreditCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_warehouse_credit_cycles(
    store: FallbackWarehouseCreditCycleStore,
    query: FallbackWarehouseCreditCycleQuery,
) -> list[FallbackWarehouseCreditCycle]:
    return query.apply(store.list())


class FallbackWarehouseCreditCycleAdjuster(Protocol):
    """One step of the fallback warehouse credit cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackWarehouseCreditCycle, value: float) -> float: ...


@dataclass
class PercentFallbackWarehouseCreditCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackWarehouseCreditCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackWarehouseCreditCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackWarehouseCreditCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentFallbackWarehouseCreditCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackWarehouseCreditCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackWarehouseCreditCycleVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: FallbackWarehouseCreditCycle, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedFallbackWarehouseCreditCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackWarehouseCreditCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackWarehouseCreditCycleEngine:
    """Runs the fallback warehouse credit cycle steps in order and keeps a trace of each."""

    steps: list[FallbackWarehouseCreditCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackWarehouseCreditCycle) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[FallbackWarehouseCreditCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_warehouse_credit_cycle_engine(flags: Registry) -> FallbackWarehouseCreditCycleEngine:
    return FallbackWarehouseCreditCycleEngine(
        steps=[PercentFallbackWarehouseCreditCycleAdjuster(percent=22.6), CapFallbackWarehouseCreditCycleAdjuster(cap=18311.0), SegmentFallbackWarehouseCreditCycleAdjuster(factors={"north": 1.29, "online": 1.05}), FallbackWarehouseCreditCycleVersionOffsetAdjuster(weight=0.82), FlaggedFallbackWarehouseCreditCycleAdjuster(flags=flags, flag="fallback-warehouse-credit-cycle-scheduled", percent=-0.2)],
        trace=[],
        floor=1.6,
        ceiling=39563.6,
    )


@dataclass
class FallbackWarehouseCreditCycleView:
    """How screens and exports show a fallback warehouse credit cycle."""

    code: str
    name: str
    score: str
    version: str
    owner_id: str
    archived_text: str
    checksum: str
    cost: str
    segment: str
    channel: str
    timezone: str
    status_label: str


def to_fallback_warehouse_credit_cycle_view(item: FallbackWarehouseCreditCycle) -> FallbackWarehouseCreditCycleView:
    return FallbackWarehouseCreditCycleView(
        code=item.code,
        name=item.name,
        score=format(item.score, ".2f"),
        version=str(item.version),
        owner_id=item.owner_id,
        archived_text=f"{item.archived}",
        checksum=item.checksum,
        cost=format(item.cost, ".2f"),
        segment=item.segment,
        channel=item.channel,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_warehouse_credit_cycle_views(
    items: list[FallbackWarehouseCreditCycle],
) -> list[FallbackWarehouseCreditCycleView]:
    views: list[FallbackWarehouseCreditCycleView] = []
    for item in items:
        views.append(to_fallback_warehouse_credit_cycle_view(item))
    return views


def sum_fallback_warehouse_credit_cycle_view(view: FallbackWarehouseCreditCycleView) -> float:
    parsed_score = float(view.score)
    parsed_version = int(view.version)
    parsed_cost = float(view.cost)
    return parsed_score + float(parsed_version) + parsed_cost


def fallback_warehouse_credit_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98229.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98229.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_warehouse_credit_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def fallback_warehouse_credit_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_regional_chargeback_targets_for_cycle(items: list[RegionalChargebackTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_warehouse_credit_cycles_from_target(
    items: list[RegionalChargebackTarget],
) -> list[FallbackWarehouseCreditCycle]:
    out: list[FallbackWarehouseCreditCycle] = []
    for item in items:
        derived = new_fallback_warehouse_credit_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_fallback_warehouse_credit_cycle(item: FallbackWarehouseCreditCycle) -> str:
    return default_chargeback_rule_bucket(item.projected_total())
