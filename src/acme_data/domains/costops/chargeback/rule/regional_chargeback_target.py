"""Regional chargeback targets: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_agreement.scheduled_idle_cluster_milestone import (
    ScheduledIdleClusterMilestone,
)
from acme_data.domains.costops.idle_cluster.cluster_agreement.seasonal_idle_cluster_slot import (
    normalize_seasonal_idle_cluster_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalChargebackTargetStatus(StrEnum):
    """Where a regional chargeback target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalChargebackTarget:
    """The record of a regional chargeback target and its current status."""

    code: str
    title: str
    partition: str
    model_id: str
    reviewer: str
    checksum: str
    tags: list[str]
    owner_team: str
    quantity: int
    status: RegionalChargebackTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackTargetStatus) -> bool:
        match self.status:
            case RegionalChargebackTargetStatus.PLANNED:
                return next_ == RegionalChargebackTargetStatus.CANCELLED
            case RegionalChargebackTargetStatus.SCHEDULED:
                match next_:
                    case RegionalChargebackTargetStatus.IN_PROGRESS:
                        return True
                return False
            case RegionalChargebackTargetStatus.IN_PROGRESS:
                return next_ == RegionalChargebackTargetStatus.COMPLETED or next_ == RegionalChargebackTargetStatus.CANCELLED
            case RegionalChargebackTargetStatus.COMPLETED:
                return next_ == RegionalChargebackTargetStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalChargebackTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RegionalChargebackTarget:
        return RegionalChargebackTarget(
            code=self.code,
            title=self.title,
            partition=self.partition,
            model_id=self.model_id,
            reviewer=self.reviewer,
            checksum=self.checksum,
            tags=self.tags,
            owner_team=self.owner_team,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_chargeback_target(code: str, title: str) -> RegionalChargebackTarget:
    """Starts a regional chargeback target in status planned."""
    return RegionalChargebackTarget(
        code=code,
        title=title,
        partition="",
        model_id="",
        reviewer="",
        checksum="",
        tags=[],
        owner_team="",
        quantity=0,
        status=RegionalChargebackTargetStatus.PLANNED,
    )


class RegionalChargebackTargetRule(Protocol):
    """A rule a regional chargeback target must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackTarget) -> list[str]: ...


@dataclass
class RegionalChargebackTargetRequiredModelIdRule:
    message: str

    def check(self, item: RegionalChargebackTarget) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackTargetRequiredPartitionRule:
    message: str

    def check(self, item: RegionalChargebackTarget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackTargetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackTarget) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackTargetAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: RegionalChargebackTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is above maximum"]
        return []


@dataclass
class RegionalChargebackTargetValidator:
    """Runs every rule of a regional chargeback target."""

    rules: list[RegionalChargebackTargetRule]

    def validate(self, item: RegionalChargebackTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalChargebackTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_target_validator() -> RegionalChargebackTargetValidator:
    return RegionalChargebackTargetValidator(
        rules=[RegionalChargebackTargetRequiredModelIdRule(message="regional chargeback target needs an entry"), RegionalChargebackTargetRequiredPartitionRule(message="regional chargeback target needs this field"), RegionalChargebackTargetQuantityRangeRule(min=80, max=86400), RegionalChargebackTargetAllowedModelIdRule(allowed=[])],
    )


class RegionalChargebackTargetStore(Protocol):
    """Keeps regional chargeback targets by code."""

    def find(self, code: str) -> RegionalChargebackTarget | None: ...

    def save(self, item: RegionalChargebackTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackTarget]: ...


@dataclass
class MemoryRegionalChargebackTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackTarget]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackTarget) -> None:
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

    def list(self) -> list[RegionalChargebackTarget]:
        out: list[RegionalChargebackTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_target_store() -> RegionalChargebackTargetStore:
    return MemoryRegionalChargebackTargetStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackTargetStore
    entries: dict[str, RegionalChargebackTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackTarget]:
        return self.inner.list()


def new_cached_regional_chargeback_target_store(
    inner: MemoryRegionalChargebackTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackTargetStore:
    return CachedRegionalChargebackTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackTargetQuery:
    """Selects regional chargeback targets. Empty fields match all."""

    owner_team: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackTarget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackTarget]) -> list[RegionalChargebackTarget]:
        matched: list[RegionalChargebackTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_targets(
    store: RegionalChargebackTargetStore,
    query: RegionalChargebackTargetQuery,
) -> list[RegionalChargebackTarget]:
    return query.apply(store.list())


class RegionalChargebackTargetModifier(Protocol):
    """One step of the regional chargeback target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackTarget, value: float) -> float: ...


@dataclass
class PercentRegionalChargebackTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalChargebackTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalChargebackTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalChargebackTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalChargebackTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalChargebackTargetQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RegionalChargebackTarget, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RegionalChargebackTargetEngine:
    """Runs the regional chargeback target steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalChargebackTarget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalChargebackTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_chargeback_target_engine() -> RegionalChargebackTargetEngine:
    return RegionalChargebackTargetEngine(
        steps=[PercentRegionalChargebackTargetAdjuster(percent=-17.2), RoundingRegionalChargebackTargetAdjuster(step=0.5), TieredRegionalChargebackTargetAdjuster(bounds=[1871.0, 2955.0, 7764.0], rates=[1.09, 0.83, 1.13]), RegionalChargebackTargetQuantityOffsetAdjuster(weight=0.84)],
        trace=[],
        floor=1.0,
        ceiling=80487.5,
    )


@dataclass
class RegionalChargebackTargetView:
    """How screens and exports show a regional chargeback target."""

    code: str
    title: str
    partition_text: str
    model_id: str
    reviewer: str
    checksum_text: str
    owner_team: str
    quantity_text: str
    status_label: str


def to_regional_chargeback_target_view(item: RegionalChargebackTarget) -> RegionalChargebackTargetView:
    return RegionalChargebackTargetView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 80),
        partition_text=item.partition,
        model_id=truncate(item.model_id, 64),
        reviewer=item.reviewer,
        checksum_text=item.checksum,
        owner_team=item.owner_team,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_regional_chargeback_target_views(
    items: list[RegionalChargebackTarget],
) -> list[RegionalChargebackTargetView]:
    views: list[RegionalChargebackTargetView] = []
    for item in items:
        views.append(to_regional_chargeback_target_view(item))
    return views


def sum_regional_chargeback_target_view(view: RegionalChargebackTargetView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class RegionalChargebackTargetReport:
    """Totals of regional chargeback targets by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_regional_chargeback_target_report(
    title: str,
    items: list[RegionalChargebackTarget],
    clock: Clock,
) -> RegionalChargebackTargetReport:
    groups: dict[str, list[RegionalChargebackTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalChargebackTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RegionalChargebackTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalChargebackTargetManager:
    """Moves regional chargeback targets through their life cycle and keeps a journal of what it did."""

    store: RegionalChargebackTargetStore
    validator: RegionalChargebackTargetValidator
    clock: Clock
    journal: list[str]
    engine: RegionalChargebackTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback target {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalChargebackTargetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalChargebackTargetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback target {code} not found")
        result = self.engine.price(item)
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


def new_regional_chargeback_target_manager(
    store: RegionalChargebackTargetStore,
    clock: Clock,
) -> RegionalChargebackTargetManager:
    return RegionalChargebackTargetManager(
        store=store,
        validator=default_regional_chargeback_target_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_chargeback_target_engine(),
    )


def normalize_regional_chargeback_target_code(code: str) -> str:
    """Puts a regional chargeback target code in its canonical RCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCT-"):
        return clean
    return f"RCT-{clean.replace(' ', '-')}"


def probe_regional_chargeback_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-chargeback-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_chargeback_target(score: float) -> str:
    """Names the band a regional chargeback target score falls in."""
    if score < 6.1:
        return "watch"
    if score < 72.3:
        return "minimal"
    return "high"


def summarize_scheduled_idle_cluster_milestones_for_target(
    items: list[ScheduledIdleClusterMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_chargeback_targets_from_milestone(
    items: list[ScheduledIdleClusterMilestone],
) -> list[RegionalChargebackTarget]:
    out: list[RegionalChargebackTarget] = []
    for item in items:
        derived = new_regional_chargeback_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_regional_chargeback_target(item: RegionalChargebackTarget) -> str:
    return normalize_seasonal_idle_cluster_slot_code(item.code)
