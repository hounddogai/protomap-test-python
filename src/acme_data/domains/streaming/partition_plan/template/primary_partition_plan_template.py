"""Primary partition plan templates: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryPartitionPlanTemplateStatus(StrEnum):
    """Where a primary partition plan template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryPartitionPlanTemplate:
    """A primary partition plan template. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    active: bool
    freshness_hours: int
    floor_value: float
    timezone: str
    approved: bool
    grace_days: int
    status: PrimaryPartitionPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPartitionPlanTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPartitionPlanTemplateStatus) -> bool:
        match self.status:
            case PrimaryPartitionPlanTemplateStatus.DRAFT:
                return next_ == PrimaryPartitionPlanTemplateStatus.ACTIVE or next_ == PrimaryPartitionPlanTemplateStatus.CLOSED
            case PrimaryPartitionPlanTemplateStatus.PENDING:
                match next_:
                    case PrimaryPartitionPlanTemplateStatus.ACTIVE:
                        return True
                return False
            case PrimaryPartitionPlanTemplateStatus.ACTIVE:
                return next_ == PrimaryPartitionPlanTemplateStatus.CLOSED
            case PrimaryPartitionPlanTemplateStatus.SUSPENDED:
                match next_:
                    case PrimaryPartitionPlanTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryPartitionPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary partition plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(float(self.quantity) - float(self.freshness_hours), 2)

    def copy(self) -> PrimaryPartitionPlanTemplate:
        return PrimaryPartitionPlanTemplate(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            active=self.active,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            timezone=self.timezone,
            approved=self.approved,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_partition_plan_template(code: str, label: str) -> PrimaryPartitionPlanTemplate:
    """Starts a primary partition plan template in status draft."""
    return PrimaryPartitionPlanTemplate(
        code=code,
        label=label,
        quantity=0,
        active=False,
        freshness_hours=0,
        floor_value=0.0,
        timezone="",
        approved=False,
        grace_days=0,
        status=PrimaryPartitionPlanTemplateStatus.DRAFT,
    )


class PrimaryPartitionPlanTemplateStore(Protocol):
    """Keeps primary partition plan templates by code."""

    def find(self, code: str) -> PrimaryPartitionPlanTemplate | None: ...

    def save(self, item: PrimaryPartitionPlanTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPartitionPlanTemplate]: ...


@dataclass
class MemoryPrimaryPartitionPlanTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPartitionPlanTemplate]
    order: list[str]

    def find(self, code: str) -> PrimaryPartitionPlanTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPartitionPlanTemplate) -> None:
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

    def list(self) -> list[PrimaryPartitionPlanTemplate]:
        out: list[PrimaryPartitionPlanTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_partition_plan_template_store() -> PrimaryPartitionPlanTemplateStore:
    return MemoryPrimaryPartitionPlanTemplateStore(items={}, order=[])


@dataclass
class CachedPrimaryPartitionPlanTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPartitionPlanTemplateStore
    entries: dict[str, PrimaryPartitionPlanTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPartitionPlanTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPartitionPlanTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPartitionPlanTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPartitionPlanTemplate]:
        return self.inner.list()


def new_cached_primary_partition_plan_template_store(
    inner: MemoryPrimaryPartitionPlanTemplateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPartitionPlanTemplateStore:
    return CachedPrimaryPartitionPlanTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPartitionPlanTemplateQuery:
    """Selects primary partition plan templates. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPartitionPlanTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPartitionPlanTemplate]) -> list[PrimaryPartitionPlanTemplate]:
        matched: list[PrimaryPartitionPlanTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_partition_plan_templates(
    store: PrimaryPartitionPlanTemplateStore,
    query: PrimaryPartitionPlanTemplateQuery,
) -> list[PrimaryPartitionPlanTemplate]:
    return query.apply(store.list())


class PrimaryPartitionPlanTemplateAdjuster(Protocol):
    """One step of the primary partition plan template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float: ...


@dataclass
class FlaggedPrimaryPartitionPlanTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPrimaryPartitionPlanTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryPartitionPlanTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelPrimaryPartitionPlanTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryPartitionPlanTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryPartitionPlanTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryPartitionPlanTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryPartitionPlanTemplateEngine:
    """Runs the primary partition plan template steps in order and keeps a trace of each."""

    steps: list[PrimaryPartitionPlanTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryPartitionPlanTemplate) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryPartitionPlanTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_partition_plan_template_engine(flags: Registry) -> PrimaryPartitionPlanTemplateEngine:
    return PrimaryPartitionPlanTemplateEngine(
        steps=[FlaggedPrimaryPartitionPlanTemplateAdjuster(flags=flags, flag="primary-partition-plan-template-strict", percent=-5.3), PercentPrimaryPartitionPlanTemplateAdjuster(percent=-17.6), TieredPrimaryPartitionPlanTemplateAdjuster(bounds=[1319.0, 1670.0, 2282.0, 8548.0], rates=[0.83, 1.11, 1.17, 1.03]), LabelPrimaryPartitionPlanTemplateAdjuster(factors={"online": 0.85, "west": 1.18}), MinimumPrimaryPartitionPlanTemplateAdjuster(minimum=46.0), RoundingPrimaryPartitionPlanTemplateAdjuster(step=0.5)],
        trace=[],
        floor=3.5,
        ceiling=99358.8,
    )


@dataclass
class PrimaryPartitionPlanTemplateReport:
    """Totals of primary partition plan templates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_partition_plan_template_report(
    title: str,
    items: list[PrimaryPartitionPlanTemplate],
    clock: Clock,
) -> PrimaryPartitionPlanTemplateReport:
    groups: dict[str, list[PrimaryPartitionPlanTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryPartitionPlanTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PrimaryPartitionPlanTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_partition_plan_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_primary_partition_plan_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-partition-plan-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_partition_plan_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_partition_plan_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
