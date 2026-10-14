"""Warehouse credit schedules: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.digest.budget_plan import BudgetPlan, budget_plan_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditScheduleStatus(StrEnum):
    """Where a warehouse credit schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditSchedule:
    """The record of a warehouse credit schedule and its current status."""

    code: str
    title: str
    segment: str
    margin: float
    floor_value: float
    owner_team: str
    drift: float
    capacity: int
    batch_size: int
    locale: str
    quantity: int
    status: WarehouseCreditScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditScheduleStatus) -> bool:
        match self.status:
            case WarehouseCreditScheduleStatus.DRAFT:
                return next_ == WarehouseCreditScheduleStatus.ACTIVE
            case WarehouseCreditScheduleStatus.PENDING:
                match next_:
                    case WarehouseCreditScheduleStatus.SUSPENDED | WarehouseCreditScheduleStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditScheduleStatus.ACTIVE:
                match next_:
                    case WarehouseCreditScheduleStatus.SUSPENDED:
                        return True
                return False
            case WarehouseCreditScheduleStatus.SUSPENDED:
                match next_:
                    case WarehouseCreditScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(self.margin + self.floor_value, 2)

    def copy(self) -> WarehouseCreditSchedule:
        return WarehouseCreditSchedule(
            code=self.code,
            title=self.title,
            segment=self.segment,
            margin=self.margin,
            floor_value=self.floor_value,
            owner_team=self.owner_team,
            drift=self.drift,
            capacity=self.capacity,
            batch_size=self.batch_size,
            locale=self.locale,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_warehouse_credit_schedule(code: str, title: str) -> WarehouseCreditSchedule:
    """Starts a warehouse credit schedule in status draft."""
    return WarehouseCreditSchedule(
        code=code,
        title=title,
        segment="",
        margin=0.0,
        floor_value=0.0,
        owner_team="",
        drift=0.0,
        capacity=0,
        batch_size=0,
        locale="",
        quantity=0,
        status=WarehouseCreditScheduleStatus.DRAFT,
    )


class WarehouseCreditScheduleRule(Protocol):
    """A rule a warehouse credit schedule must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditSchedule) -> list[str]: ...


@dataclass
class WarehouseCreditScheduleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditSchedule) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditScheduleCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditScheduleDriftRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditSchedule) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditScheduleRequiredTitleRule:
    message: str

    def check(self, item: WarehouseCreditSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditScheduleRequiredSegmentRule:
    message: str

    def check(self, item: WarehouseCreditSchedule) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditScheduleValidator:
    """Runs every rule of a warehouse credit schedule."""

    rules: list[WarehouseCreditScheduleRule]

    def validate(self, item: WarehouseCreditSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_schedule_validator() -> WarehouseCreditScheduleValidator:
    return WarehouseCreditScheduleValidator(
        rules=[WarehouseCreditScheduleOwnerTeamLengthRule(max_length=120), WarehouseCreditScheduleCodeLengthRule(max_length=80), WarehouseCreditScheduleDriftRangeRule(min=0.6, max=3763.1), WarehouseCreditScheduleRequiredTitleRule(message="warehouse credit schedule needs an entry"), WarehouseCreditScheduleRequiredSegmentRule(message="warehouse credit schedule needs a value")],
    )


class WarehouseCreditScheduleStore(Protocol):
    """Keeps warehouse credit schedules by code."""

    def find(self, code: str) -> WarehouseCreditSchedule | None: ...

    def save(self, item: WarehouseCreditSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditSchedule]: ...


@dataclass
class MemoryWarehouseCreditScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditSchedule]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditSchedule) -> None:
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

    def list(self) -> list[WarehouseCreditSchedule]:
        out: list[WarehouseCreditSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_schedule_store() -> WarehouseCreditScheduleStore:
    return MemoryWarehouseCreditScheduleStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditScheduleStore
    entries: dict[str, WarehouseCreditSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditSchedule]:
        return self.inner.list()


def new_cached_warehouse_credit_schedule_store(
    inner: MemoryWarehouseCreditScheduleStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditScheduleStore:
    return CachedWarehouseCreditScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditScheduleQuery:
    """Selects warehouse credit schedules. Empty fields match all."""

    segment: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditSchedule]) -> list[WarehouseCreditSchedule]:
        matched: list[WarehouseCreditSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_schedules(
    store: WarehouseCreditScheduleStore,
    query: WarehouseCreditScheduleQuery,
) -> list[WarehouseCreditSchedule]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditScheduleView:
    """How screens and exports show a warehouse credit schedule."""

    code: str
    title: str
    segment_text: str
    margin_text: str
    floor_value: str
    owner_team: str
    drift: str
    capacity_text: str
    batch_size: str
    locale: str
    quantity: str
    status_label: str


def to_warehouse_credit_schedule_view(item: WarehouseCreditSchedule) -> WarehouseCreditScheduleView:
    return WarehouseCreditScheduleView(
        code=item.code,
        title=item.title,
        segment_text=truncate(item.segment, 40),
        margin_text=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        owner_team=item.owner_team,
        drift=format(item.drift, ".2f"),
        capacity_text=str(item.capacity),
        batch_size=str(item.batch_size),
        locale=item.locale,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_schedule_views(items: list[WarehouseCreditSchedule]) -> list[WarehouseCreditScheduleView]:
    views: list[WarehouseCreditScheduleView] = []
    for item in items:
        views.append(to_warehouse_credit_schedule_view(item))
    return views


def sum_warehouse_credit_schedule_view(view: WarehouseCreditScheduleView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift)
    return parsed_margin + parsed_floor_value + parsed_drift


@dataclass
class WarehouseCreditScheduleReport:
    """Totals of warehouse credit schedules by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_warehouse_credit_schedule_report(
    title: str,
    items: list[WarehouseCreditSchedule],
    clock: Clock,
) -> WarehouseCreditScheduleReport:
    groups: dict[str, list[WarehouseCreditSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return WarehouseCreditScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_warehouse_credit_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_budget_plans_for_schedule(items: list[BudgetPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_warehouse_credit_schedules_from_plan(items: list[BudgetPlan]) -> list[WarehouseCreditSchedule]:
    out: list[WarehouseCreditSchedule] = []
    for item in items:
        derived = new_warehouse_credit_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_warehouse_credit_schedule(item: WarehouseCreditSchedule) -> float:
    return budget_plan_weight(6, True)
