"""Lenient shadow allocations: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.variance.legacy_deployment_variance import LegacyDeploymentVariance
from acme_data.domains.mlops.deployment.variance.pending_deployment_request import pending_deployment_request_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientShadowAllocationStatus(StrEnum):
    """Where a lenient shadow allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientShadowAllocation:
    """One lenient shadow allocation, with what the planners need to act on it."""

    code: str
    label: str
    unit: str
    ratio: float
    checksum: str
    timezone: str
    channel: str
    budget: float
    accuracy: float
    rate: float
    cost: float
    status: LenientShadowAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientShadowAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientShadowAllocationStatus) -> bool:
        match self.status:
            case LenientShadowAllocationStatus.DRAFT:
                return next_ == LenientShadowAllocationStatus.PENDING or next_ == LenientShadowAllocationStatus.ACTIVE
            case LenientShadowAllocationStatus.PENDING:
                return next_ == LenientShadowAllocationStatus.ACTIVE or next_ == LenientShadowAllocationStatus.CLOSED
            case LenientShadowAllocationStatus.ACTIVE:
                match next_:
                    case LenientShadowAllocationStatus.SUSPENDED | LenientShadowAllocationStatus.CLOSED:
                        return True
                return False
            case LenientShadowAllocationStatus.SUSPENDED:
                return next_ == LenientShadowAllocationStatus.CLOSED
        return False

    def move_to(self, next_: LenientShadowAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient shadow allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(self.budget * self.rate, 2)

    def copy(self) -> LenientShadowAllocation:
        return LenientShadowAllocation(
            code=self.code,
            label=self.label,
            unit=self.unit,
            ratio=self.ratio,
            checksum=self.checksum,
            timezone=self.timezone,
            channel=self.channel,
            budget=self.budget,
            accuracy=self.accuracy,
            rate=self.rate,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_shadow_allocation(code: str, label: str) -> LenientShadowAllocation:
    """Starts a lenient shadow allocation in status draft."""
    return LenientShadowAllocation(
        code=code,
        label=label,
        unit="",
        ratio=0.0,
        checksum="",
        timezone="",
        channel="",
        budget=0.0,
        accuracy=0.0,
        rate=0.0,
        cost=0.0,
        status=LenientShadowAllocationStatus.DRAFT,
    )


class LenientShadowAllocationRule(Protocol):
    """A rule a lenient shadow allocation must pass. Check returns its problems, or none."""

    def check(self, item: LenientShadowAllocation) -> list[str]: ...


@dataclass
class LenientShadowAllocationRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientShadowAllocation) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class LenientShadowAllocationCodePrefixRule:
    prefix: str

    def check(self, item: LenientShadowAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientShadowAllocationLabelLengthRule:
    max_length: int

    def check(self, item: LenientShadowAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientShadowAllocationValidator:
    """Runs every rule of a lenient shadow allocation."""

    rules: list[LenientShadowAllocationRule]

    def validate(self, item: LenientShadowAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientShadowAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientShadowAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_shadow_allocation_validator() -> LenientShadowAllocationValidator:
    return LenientShadowAllocationValidator(
        rules=[LenientShadowAllocationRateRangeRule(min=0.9, max=2235.5), LenientShadowAllocationCodePrefixRule(prefix="OPS"), LenientShadowAllocationLabelLengthRule(max_length=64)],
    )


class LenientShadowAllocationStore(Protocol):
    """Keeps lenient shadow allocations by code."""

    def find(self, code: str) -> LenientShadowAllocation | None: ...

    def save(self, item: LenientShadowAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientShadowAllocation]: ...


@dataclass
class MemoryLenientShadowAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientShadowAllocation]
    order: list[str]

    def find(self, code: str) -> LenientShadowAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientShadowAllocation) -> None:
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

    def list(self) -> list[LenientShadowAllocation]:
        out: list[LenientShadowAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_shadow_allocation_store() -> LenientShadowAllocationStore:
    return MemoryLenientShadowAllocationStore(items={}, order=[])


@dataclass
class CachedLenientShadowAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientShadowAllocationStore
    entries: dict[str, LenientShadowAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientShadowAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientShadowAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientShadowAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientShadowAllocation]:
        return self.inner.list()


def new_cached_lenient_shadow_allocation_store(
    inner: MemoryLenientShadowAllocationStore,
    ttl: int,
    clock: Clock,
) -> LenientShadowAllocationStore:
    return CachedLenientShadowAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientShadowAllocationQuery:
    """Selects lenient shadow allocations. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientShadowAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientShadowAllocation]) -> list[LenientShadowAllocation]:
        matched: list[LenientShadowAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_shadow_allocations(
    store: LenientShadowAllocationStore,
    query: LenientShadowAllocationQuery,
) -> list[LenientShadowAllocation]:
    return query.apply(store.list())


class LenientShadowAllocationAdjuster(Protocol):
    """One step of the lenient shadow allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientShadowAllocation, value: float) -> float: ...


@dataclass
class MinimumLenientShadowAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientShadowAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientShadowAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientShadowAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientShadowAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientShadowAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientShadowAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientShadowAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientShadowAllocationEngine:
    """Runs the lenient shadow allocation steps in order and keeps a trace of each."""

    steps: list[LenientShadowAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientShadowAllocation) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[LenientShadowAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_shadow_allocation_engine(flags: Registry) -> LenientShadowAllocationEngine:
    return LenientShadowAllocationEngine(
        steps=[MinimumLenientShadowAllocationAdjuster(minimum=35.1), TieredLenientShadowAllocationAdjuster(bounds=[5173.0, 5223.0, 7680.0, 8223.0], rates=[1.2, 0.89, 1.1, 0.99]), PercentLenientShadowAllocationAdjuster(percent=-4.9), FlaggedLenientShadowAllocationAdjuster(flags=flags, flag="lenient-shadow-allocation-fallback", percent=-1.3)],
        trace=[],
        floor=4.8,
        ceiling=96570.0,
    )


@dataclass
class LenientShadowAllocationReport:
    """Totals of lenient shadow allocations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_lenient_shadow_allocation_report(
    title: str,
    items: list[LenientShadowAllocation],
    clock: Clock,
) -> LenientShadowAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientShadowAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_shadow_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86200.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86200.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_shadow_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def lenient_shadow_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_legacy_deployment_variances_for_allocation(items: list[LegacyDeploymentVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_shadow_allocations_from_variance(
    items: list[LegacyDeploymentVariance],
) -> list[LenientShadowAllocation]:
    out: list[LenientShadowAllocation] = []
    for item in items:
        derived = new_lenient_shadow_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_lenient_shadow_allocation(item: LenientShadowAllocation) -> float:
    return pending_deployment_request_weight(4, True)
