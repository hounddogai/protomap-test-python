"""Weighted partition plan groups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedPartitionPlanGroupStatus(StrEnum):
    """Where a weighted partition plan group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedPartitionPlanGroup:
    """A weighted partition plan group. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    owner_id: str
    ceiling: float
    status: WeightedPartitionPlanGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPartitionPlanGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedPartitionPlanGroupStatus) -> bool:
        match self.status:
            case WeightedPartitionPlanGroupStatus.REQUESTED:
                match next_:
                    case WeightedPartitionPlanGroupStatus.REVOKED:
                        return True
                return False
            case WeightedPartitionPlanGroupStatus.GRANTED:
                match next_:
                    case WeightedPartitionPlanGroupStatus.REVOKED | WeightedPartitionPlanGroupStatus.EXPIRED:
                        return True
                return False
            case WeightedPartitionPlanGroupStatus.REVOKED:
                return next_ == WeightedPartitionPlanGroupStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedPartitionPlanGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted partition plan group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(float(self.duration_minutes) + self.ceiling, 2)

    def copy(self) -> WeightedPartitionPlanGroup:
        return WeightedPartitionPlanGroup(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            owner_id=self.owner_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_partition_plan_group(code: str, label: str) -> WeightedPartitionPlanGroup:
    """Starts a weighted partition plan group in status requested."""
    return WeightedPartitionPlanGroup(
        code=code,
        label=label,
        duration_minutes=0,
        owner_id="",
        ceiling=0.0,
        status=WeightedPartitionPlanGroupStatus.REQUESTED,
    )


class WeightedPartitionPlanGroupRule(Protocol):
    """A rule a weighted partition plan group must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPartitionPlanGroup) -> list[str]: ...


@dataclass
class WeightedPartitionPlanGroupOwnerIdLengthRule:
    max_length: int

    def check(self, item: WeightedPartitionPlanGroup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPartitionPlanGroupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedPartitionPlanGroup) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedPartitionPlanGroupRequiredLabelRule:
    message: str

    def check(self, item: WeightedPartitionPlanGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanGroupValidator:
    """Runs every rule of a weighted partition plan group."""

    rules: list[WeightedPartitionPlanGroupRule]

    def validate(self, item: WeightedPartitionPlanGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedPartitionPlanGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPartitionPlanGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_partition_plan_group_validator() -> WeightedPartitionPlanGroupValidator:
    return WeightedPartitionPlanGroupValidator(
        rules=[WeightedPartitionPlanGroupOwnerIdLengthRule(max_length=255), WeightedPartitionPlanGroupCeilingRangeRule(min=3.5, max=4902.7), WeightedPartitionPlanGroupRequiredLabelRule(message="weighted partition plan group needs this field")],
    )


class WeightedPartitionPlanGroupStore(Protocol):
    """Keeps weighted partition plan groups by code."""

    def find(self, code: str) -> WeightedPartitionPlanGroup | None: ...

    def save(self, item: WeightedPartitionPlanGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedPartitionPlanGroup]: ...


@dataclass
class MemoryWeightedPartitionPlanGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedPartitionPlanGroup]
    order: list[str]

    def find(self, code: str) -> WeightedPartitionPlanGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedPartitionPlanGroup) -> None:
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

    def list(self) -> list[WeightedPartitionPlanGroup]:
        out: list[WeightedPartitionPlanGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_partition_plan_group_store() -> WeightedPartitionPlanGroupStore:
    return MemoryWeightedPartitionPlanGroupStore(items={}, order=[])


@dataclass
class CachedWeightedPartitionPlanGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedPartitionPlanGroupStore
    entries: dict[str, WeightedPartitionPlanGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedPartitionPlanGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedPartitionPlanGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedPartitionPlanGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedPartitionPlanGroup]:
        return self.inner.list()


def new_cached_weighted_partition_plan_group_store(
    inner: MemoryWeightedPartitionPlanGroupStore,
    ttl: int,
    clock: Clock,
) -> WeightedPartitionPlanGroupStore:
    return CachedWeightedPartitionPlanGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedPartitionPlanGroupQuery:
    """Selects weighted partition plan groups. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedPartitionPlanGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedPartitionPlanGroup]) -> list[WeightedPartitionPlanGroup]:
        matched: list[WeightedPartitionPlanGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_partition_plan_groups(
    store: WeightedPartitionPlanGroupStore,
    query: WeightedPartitionPlanGroupQuery,
) -> list[WeightedPartitionPlanGroup]:
    return query.apply(store.list())


class WeightedPartitionPlanGroupModifier(Protocol):
    """One step of the weighted partition plan group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedPartitionPlanGroup, value: float) -> float: ...


@dataclass
class TieredWeightedPartitionPlanGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedPartitionPlanGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedPartitionPlanGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedPartitionPlanGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedPartitionPlanGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedPartitionPlanGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedPartitionPlanGroupEngine:
    """Runs the weighted partition plan group steps in order and keeps a trace of each."""

    steps: list[WeightedPartitionPlanGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedPartitionPlanGroup) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[WeightedPartitionPlanGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_partition_plan_group_engine() -> WeightedPartitionPlanGroupEngine:
    return WeightedPartitionPlanGroupEngine(
        steps=[TieredWeightedPartitionPlanGroupAdjuster(bounds=[198.0, 4118.0], rates=[1.07, 0.95]), MinimumWeightedPartitionPlanGroupAdjuster(minimum=5.7), RoundingWeightedPartitionPlanGroupAdjuster(step=0.1)],
        trace=[],
        floor=4.1,
        ceiling=26343.9,
    )


@dataclass
class WeightedPartitionPlanGroupView:
    """How screens and exports show a weighted partition plan group."""

    code: str
    label: str
    duration_minutes: str
    owner_id: str
    ceiling: str
    status_label: str


def to_weighted_partition_plan_group_view(item: WeightedPartitionPlanGroup) -> WeightedPartitionPlanGroupView:
    return WeightedPartitionPlanGroupView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        owner_id=item.owner_id,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_partition_plan_group_views(
    items: list[WeightedPartitionPlanGroup],
) -> list[WeightedPartitionPlanGroupView]:
    views: list[WeightedPartitionPlanGroupView] = []
    for item in items:
        views.append(to_weighted_partition_plan_group_view(item))
    return views


def sum_weighted_partition_plan_group_view(view: WeightedPartitionPlanGroupView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + parsed_ceiling


@dataclass
class WeightedPartitionPlanGroupReport:
    """Totals of weighted partition plan groups by label."""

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


def build_weighted_partition_plan_group_report(
    title: str,
    items: list[WeightedPartitionPlanGroup],
    clock: Clock,
) -> WeightedPartitionPlanGroupReport:
    groups: dict[str, list[WeightedPartitionPlanGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedPartitionPlanGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return WeightedPartitionPlanGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedPartitionPlanGroupManager:
    """Moves weighted partition plan groups through their life cycle and keeps a journal of what it did."""

    store: WeightedPartitionPlanGroupStore
    validator: WeightedPartitionPlanGroupValidator
    clock: Clock
    journal: list[str]
    engine: WeightedPartitionPlanGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan group {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedPartitionPlanGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedPartitionPlanGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_weighted_partition_plan_group_manager(
    store: WeightedPartitionPlanGroupStore,
    clock: Clock,
) -> WeightedPartitionPlanGroupManager:
    return WeightedPartitionPlanGroupManager(
        store=store,
        validator=default_weighted_partition_plan_group_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_partition_plan_group_engine(),
    )


def normalize_weighted_partition_plan_group_code(code: str) -> str:
    """Puts a weighted partition plan group code in its canonical WPPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPPG-"):
        return clean
    return f"WPPG-{clean.replace(' ', '-')}"


def classify_weighted_partition_plan_group(score: float) -> str:
    """Names the band a weighted partition plan group score falls in."""
    if score < 15.0:
        return "minimal"
    if score < 19.5:
        return "high"
    if score < 24.0:
        return "watch"
    if score < 96.1:
        return "medium"
    return "elevated"


def weighted_partition_plan_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
