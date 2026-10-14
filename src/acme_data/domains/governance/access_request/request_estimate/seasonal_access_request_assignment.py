"""Seasonal access request assignments: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAccessRequestAssignmentStatus(StrEnum):
    """Where a seasonal access request assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalAccessRequestAssignment:
    """One seasonal access request assignment, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    owner_team: str
    contact_email: str
    amount: float
    status: SeasonalAccessRequestAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAccessRequestAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalAccessRequestAssignmentStatus) -> bool:
        match self.status:
            case SeasonalAccessRequestAssignmentStatus.PROPOSED:
                match next_:
                    case SeasonalAccessRequestAssignmentStatus.REJECTED | SeasonalAccessRequestAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalAccessRequestAssignmentStatus.APPROVED:
                return next_ == SeasonalAccessRequestAssignmentStatus.REJECTED
            case SeasonalAccessRequestAssignmentStatus.REJECTED:
                match next_:
                    case SeasonalAccessRequestAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAccessRequestAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal access request assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal access request assignment'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> SeasonalAccessRequestAssignment:
        return SeasonalAccessRequestAssignment(
            code=self.code,
            name=self.name,
            category=self.category,
            owner_team=self.owner_team,
            contact_email=self.contact_email,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_access_request_assignment(code: str, name: str) -> SeasonalAccessRequestAssignment:
    """Starts a seasonal access request assignment in status proposed."""
    return SeasonalAccessRequestAssignment(
        code=code,
        name=name,
        category="",
        owner_team="",
        contact_email="",
        amount=0.0,
        status=SeasonalAccessRequestAssignmentStatus.PROPOSED,
    )


class SeasonalAccessRequestAssignmentStore(Protocol):
    """Keeps seasonal access request assignments by code."""

    def find(self, code: str) -> SeasonalAccessRequestAssignment | None: ...

    def save(self, item: SeasonalAccessRequestAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAccessRequestAssignment]: ...


@dataclass
class MemorySeasonalAccessRequestAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAccessRequestAssignment]
    order: list[str]

    def find(self, code: str) -> SeasonalAccessRequestAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAccessRequestAssignment) -> None:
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

    def list(self) -> list[SeasonalAccessRequestAssignment]:
        out: list[SeasonalAccessRequestAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_access_request_assignment_store() -> SeasonalAccessRequestAssignmentStore:
    return MemorySeasonalAccessRequestAssignmentStore(items={}, order=[])


@dataclass
class CachedSeasonalAccessRequestAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAccessRequestAssignmentStore
    entries: dict[str, SeasonalAccessRequestAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAccessRequestAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAccessRequestAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAccessRequestAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAccessRequestAssignment]:
        return self.inner.list()


def new_cached_seasonal_access_request_assignment_store(
    inner: MemorySeasonalAccessRequestAssignmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAccessRequestAssignmentStore:
    return CachedSeasonalAccessRequestAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAccessRequestAssignmentQuery:
    """Selects seasonal access request assignments. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAccessRequestAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAccessRequestAssignment]) -> list[SeasonalAccessRequestAssignment]:
        matched: list[SeasonalAccessRequestAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_access_request_assignments(
    store: SeasonalAccessRequestAssignmentStore,
    query: SeasonalAccessRequestAssignmentQuery,
) -> list[SeasonalAccessRequestAssignment]:
    return query.apply(store.list())


class SeasonalAccessRequestAssignmentFactor(Protocol):
    """One step of the seasonal access request assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float: ...


@dataclass
class PercentSeasonalAccessRequestAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalAccessRequestAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalAccessRequestAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalAccessRequestAssignmentAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CategorySeasonalAccessRequestAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalAccessRequestAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalAccessRequestAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalAccessRequestAssignmentEngine:
    """Runs the seasonal access request assignment steps in order and keeps a trace of each."""

    steps: list[SeasonalAccessRequestAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalAccessRequestAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalAccessRequestAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_access_request_assignment_engine(flags: Registry) -> SeasonalAccessRequestAssignmentEngine:
    return SeasonalAccessRequestAssignmentEngine(
        steps=[PercentSeasonalAccessRequestAssignmentAdjuster(percent=-11.8), TieredSeasonalAccessRequestAssignmentAdjuster(bounds=[2447.0, 7853.0, 8650.0], rates=[0.93, 0.84, 0.89]), RoundingSeasonalAccessRequestAssignmentAdjuster(step=0.05), SeasonalAccessRequestAssignmentAmountOffsetAdjuster(weight=0.47), CategorySeasonalAccessRequestAssignmentAdjuster(factors={"south": 0.74, "east": 0.97, "west": 0.99}), FlaggedSeasonalAccessRequestAssignmentAdjuster(flags=flags, flag="seasonal-access-request-assignment-adaptive", percent=9.0)],
        trace=[],
        floor=0.6,
        ceiling=61759.5,
    )


@dataclass
class SeasonalAccessRequestAssignmentView:
    """How screens and exports show a seasonal access request assignment."""

    code_text: str
    name: str
    category_text: str
    owner_team_text: str
    contact_email_text: str
    amount: str
    status_label: str


def to_seasonal_access_request_assignment_view(
    item: SeasonalAccessRequestAssignment,
) -> SeasonalAccessRequestAssignmentView:
    return SeasonalAccessRequestAssignmentView(
        code_text=item.code,
        name=item.name,
        category_text=item.category,
        owner_team_text=item.owner_team,
        contact_email_text=item.contact_email,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_access_request_assignment_views(
    items: list[SeasonalAccessRequestAssignment],
) -> list[SeasonalAccessRequestAssignmentView]:
    views: list[SeasonalAccessRequestAssignmentView] = []
    for item in items:
        views.append(to_seasonal_access_request_assignment_view(item))
    return views


def sum_seasonal_access_request_assignment_view(view: SeasonalAccessRequestAssignmentView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class SeasonalAccessRequestAssignmentReport:
    """Totals of seasonal access request assignments by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_seasonal_access_request_assignment_report(
    title: str,
    items: list[SeasonalAccessRequestAssignment],
    clock: Clock,
) -> SeasonalAccessRequestAssignmentReport:
    groups: dict[str, list[SeasonalAccessRequestAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalAccessRequestAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalAccessRequestAssignmentReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def seasonal_access_request_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51184.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51184.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_access_request_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_seasonal_access_request_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
