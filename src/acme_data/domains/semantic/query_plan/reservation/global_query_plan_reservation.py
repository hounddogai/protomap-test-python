"""Global query plan reservations: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalQueryPlanReservationStatus(StrEnum):
    """Where a global query plan reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalQueryPlanReservation:
    """One global query plan reservation, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    margin: float
    channel: str
    checksum: str
    owner_team: str
    unit: str
    status: GlobalQueryPlanReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryPlanReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryPlanReservationStatus) -> bool:
        match self.status:
            case GlobalQueryPlanReservationStatus.DRAFT:
                return next_ == GlobalQueryPlanReservationStatus.PENDING or next_ == GlobalQueryPlanReservationStatus.SUSPENDED
            case GlobalQueryPlanReservationStatus.PENDING:
                match next_:
                    case GlobalQueryPlanReservationStatus.SUSPENDED:
                        return True
                return False
            case GlobalQueryPlanReservationStatus.ACTIVE:
                match next_:
                    case GlobalQueryPlanReservationStatus.SUSPENDED | GlobalQueryPlanReservationStatus.CLOSED:
                        return True
                return False
            case GlobalQueryPlanReservationStatus.SUSPENDED:
                return next_ == GlobalQueryPlanReservationStatus.CLOSED
        return False

    def move_to(self, next_: GlobalQueryPlanReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query plan reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(self.score - self.margin, 2)

    def copy(self) -> GlobalQueryPlanReservation:
        return GlobalQueryPlanReservation(
            code=self.code,
            label=self.label,
            score=self.score,
            margin=self.margin,
            channel=self.channel,
            checksum=self.checksum,
            owner_team=self.owner_team,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_query_plan_reservation(code: str, label: str) -> GlobalQueryPlanReservation:
    """Starts a global query plan reservation in status draft."""
    return GlobalQueryPlanReservation(
        code=code,
        label=label,
        score=0.0,
        margin=0.0,
        channel="",
        checksum="",
        owner_team="",
        unit="",
        status=GlobalQueryPlanReservationStatus.DRAFT,
    )


class GlobalQueryPlanReservationRule(Protocol):
    """A rule a global query plan reservation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryPlanReservation) -> list[str]: ...


@dataclass
class GlobalQueryPlanReservationCodeLengthRule:
    max_length: int

    def check(self, item: GlobalQueryPlanReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryPlanReservationAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: GlobalQueryPlanReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is stale"]
        return []


@dataclass
class GlobalQueryPlanReservationLabelLengthRule:
    max_length: int

    def check(self, item: GlobalQueryPlanReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryPlanReservationValidator:
    """Runs every rule of a global query plan reservation."""

    rules: list[GlobalQueryPlanReservationRule]

    def validate(self, item: GlobalQueryPlanReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalQueryPlanReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryPlanReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_plan_reservation_validator() -> GlobalQueryPlanReservationValidator:
    return GlobalQueryPlanReservationValidator(
        rules=[GlobalQueryPlanReservationCodeLengthRule(max_length=86400), GlobalQueryPlanReservationAllowedOwnerTeamRule(allowed=[]), GlobalQueryPlanReservationLabelLengthRule(max_length=3600)],
    )


class GlobalQueryPlanReservationStore(Protocol):
    """Keeps global query plan reservations by code."""

    def find(self, code: str) -> GlobalQueryPlanReservation | None: ...

    def save(self, item: GlobalQueryPlanReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryPlanReservation]: ...


@dataclass
class MemoryGlobalQueryPlanReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryPlanReservation]
    order: list[str]

    def find(self, code: str) -> GlobalQueryPlanReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryPlanReservation) -> None:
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

    def list(self) -> list[GlobalQueryPlanReservation]:
        out: list[GlobalQueryPlanReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_plan_reservation_store() -> GlobalQueryPlanReservationStore:
    return MemoryGlobalQueryPlanReservationStore(items={}, order=[])


@dataclass
class CachedGlobalQueryPlanReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryPlanReservationStore
    entries: dict[str, GlobalQueryPlanReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryPlanReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryPlanReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryPlanReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryPlanReservation]:
        return self.inner.list()


def new_cached_global_query_plan_reservation_store(
    inner: MemoryGlobalQueryPlanReservationStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryPlanReservationStore:
    return CachedGlobalQueryPlanReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryPlanReservationQuery:
    """Selects global query plan reservations. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryPlanReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryPlanReservation]) -> list[GlobalQueryPlanReservation]:
        matched: list[GlobalQueryPlanReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_plan_reservations(
    store: GlobalQueryPlanReservationStore,
    query: GlobalQueryPlanReservationQuery,
) -> list[GlobalQueryPlanReservation]:
    return query.apply(store.list())


class GlobalQueryPlanReservationAdjuster(Protocol):
    """One step of the global query plan reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryPlanReservation, value: float) -> float: ...


@dataclass
class TieredGlobalQueryPlanReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalQueryPlanReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalQueryPlanReservationScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: GlobalQueryPlanReservation, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentGlobalQueryPlanReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalQueryPlanReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalQueryPlanReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQueryPlanReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalQueryPlanReservationEngine:
    """Runs the global query plan reservation steps in order and keeps a trace of each."""

    steps: list[GlobalQueryPlanReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalQueryPlanReservation) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalQueryPlanReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_query_plan_reservation_engine(flags: Registry) -> GlobalQueryPlanReservationEngine:
    return GlobalQueryPlanReservationEngine(
        steps=[TieredGlobalQueryPlanReservationAdjuster(bounds=[5460.0, 5578.0, 7673.0], rates=[1.01, 1.18, 1.14]), GlobalQueryPlanReservationScoreOffsetAdjuster(weight=0.5), PercentGlobalQueryPlanReservationAdjuster(percent=3.2), FlaggedGlobalQueryPlanReservationAdjuster(flags=flags, flag="global-query-plan-reservation-regional", percent=2.0)],
        trace=[],
        floor=1.6,
        ceiling=5900.6,
    )


@dataclass
class GlobalQueryPlanReservationView:
    """How screens and exports show a global query plan reservation."""

    code: str
    label: str
    score: str
    margin: str
    channel: str
    checksum: str
    owner_team: str
    unit_text: str
    status_label: str


def to_global_query_plan_reservation_view(item: GlobalQueryPlanReservation) -> GlobalQueryPlanReservationView:
    return GlobalQueryPlanReservationView(
        code=item.code,
        label=truncate(item.label, 40),
        score=format(item.score, ".2f"),
        margin=format(item.margin, ".2f"),
        channel=truncate(item.channel, 64),
        checksum=item.checksum,
        owner_team=item.owner_team,
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_global_query_plan_reservation_views(
    items: list[GlobalQueryPlanReservation],
) -> list[GlobalQueryPlanReservationView]:
    views: list[GlobalQueryPlanReservationView] = []
    for item in items:
        views.append(to_global_query_plan_reservation_view(item))
    return views


def sum_global_query_plan_reservation_view(view: GlobalQueryPlanReservationView) -> float:
    parsed_score = float(view.score)
    parsed_margin = float(view.margin)
    return parsed_score + parsed_margin


@dataclass
class GlobalQueryPlanReservationReport:
    """Totals of global query plan reservations by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_query_plan_reservation_report(
    title: str,
    items: list[GlobalQueryPlanReservation],
    clock: Clock,
) -> GlobalQueryPlanReservationReport:
    groups: dict[str, list[GlobalQueryPlanReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalQueryPlanReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return GlobalQueryPlanReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_query_plan_reservation(score: float) -> str:
    """Names the band a global query plan reservation score falls in."""
    if score < 19.6:
        return "critical"
    if score < 57.1:
        return "ok"
    if score < 77.3:
        return "watch"
    return "low"


def global_query_plan_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_query_plan_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
