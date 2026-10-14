"""View assignments: the record, its validation rules, stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.forecast.measure_window import MeasureWindow, normalize_measure_window_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewAssignmentStatus(StrEnum):
    """Where a view assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ViewAssignment:
    """One view assignment, with what the planners need to act on it."""

    code: str
    name: str
    feature_name: str
    country: str
    window_days: int
    status: ViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ViewAssignmentStatus) -> bool:
        match self.status:
            case ViewAssignmentStatus.DRAFT:
                return next_ == ViewAssignmentStatus.PENDING or next_ == ViewAssignmentStatus.ACTIVE
            case ViewAssignmentStatus.PENDING:
                return next_ == ViewAssignmentStatus.ACTIVE or next_ == ViewAssignmentStatus.SUSPENDED
            case ViewAssignmentStatus.ACTIVE:
                return next_ == ViewAssignmentStatus.SUSPENDED or next_ == ViewAssignmentStatus.CLOSED
            case ViewAssignmentStatus.SUSPENDED:
                match next_:
                    case ViewAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ViewAssignment:
        return ViewAssignment(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            country=self.country,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_view_assignment(code: str, name: str) -> ViewAssignment:
    """Starts a view assignment in status draft."""
    return ViewAssignment(
        code=code,
        name=name,
        feature_name="",
        country="",
        window_days=0,
        status=ViewAssignmentStatus.DRAFT,
    )


class ViewAssignmentRule(Protocol):
    """A rule a view assignment must pass. Check returns its problems, or none."""

    def check(self, item: ViewAssignment) -> list[str]: ...


@dataclass
class ViewAssignmentRequiredNameRule:
    message: str

    def check(self, item: ViewAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAssignmentRequiredFeatureNameRule:
    message: str

    def check(self, item: ViewAssignment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ViewAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ViewAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ViewAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewAssignmentValidator:
    """Runs every rule of a view assignment."""

    rules: list[ViewAssignmentRule]

    def validate(self, item: ViewAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_assignment_validator() -> ViewAssignmentValidator:
    return ViewAssignmentValidator(
        rules=[ViewAssignmentRequiredNameRule(message="view assignment needs a value"), ViewAssignmentRequiredFeatureNameRule(message="view assignment needs a value"), ViewAssignmentAllowedCodeRule(allowed=["manual"]), ViewAssignmentCodeLengthRule(max_length=120)],
    )


class ViewAssignmentStore(Protocol):
    """Keeps view assignments by code."""

    def find(self, code: str) -> ViewAssignment | None: ...

    def save(self, item: ViewAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewAssignment]: ...


@dataclass
class MemoryViewAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewAssignment]
    order: list[str]

    def find(self, code: str) -> ViewAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewAssignment) -> None:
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

    def list(self) -> list[ViewAssignment]:
        out: list[ViewAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_assignment_store() -> ViewAssignmentStore:
    return MemoryViewAssignmentStore(items={}, order=[])


@dataclass
class CachedViewAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewAssignmentStore
    entries: dict[str, ViewAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewAssignment]:
        return self.inner.list()


def new_cached_view_assignment_store(
    inner: MemoryViewAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ViewAssignmentStore:
    return CachedViewAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewAssignmentQuery:
    """Selects view assignments. Empty fields match all."""

    country: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewAssignment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewAssignment]) -> list[ViewAssignment]:
        matched: list[ViewAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_assignments(store: ViewAssignmentStore, query: ViewAssignmentQuery) -> list[ViewAssignment]:
    return query.apply(store.list())


class ViewAssignmentModifier(Protocol):
    """One step of the view assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewAssignment, value: float) -> float: ...


@dataclass
class ViewAssignmentWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ViewAssignment, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingViewAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentViewAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredViewAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedViewAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryViewAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ViewAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ViewAssignmentEngine:
    """Runs the view assignment steps in order and keeps a trace of each."""

    steps: list[ViewAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewAssignment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ViewAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_assignment_engine(flags: Registry) -> ViewAssignmentEngine:
    return ViewAssignmentEngine(
        steps=[ViewAssignmentWindowDaysOffsetAdjuster(weight=1.63), RoundingViewAssignmentAdjuster(step=5.0), PercentViewAssignmentAdjuster(percent=-20.4), TieredViewAssignmentAdjuster(bounds=[2426.0, 3720.0, 5450.0, 6507.0], rates=[0.95, 0.88, 0.96, 1.13]), FlaggedViewAssignmentAdjuster(flags=flags, flag="view-assignment-batched", percent=-4.0), CountryViewAssignmentAdjuster(factors={"retail": 1.13, "east": 0.99, "central": 0.94})],
        trace=[],
        floor=3.6,
        ceiling=64690.1,
    )


@dataclass
class ViewAssignmentReport:
    """Totals of view assignments by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_view_assignment_report(title: str, items: list[ViewAssignment], clock: Clock) -> ViewAssignmentReport:
    groups: dict[str, list[ViewAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_view_assignment_code(code: str) -> str:
    """Puts a view assignment code in its canonical VA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VA-"):
        return clean
    return f"VA-{clean.replace(' ', '-')}"


def view_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_view_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_measure_windows_for_assignment(items: list[MeasureWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_view_assignments_from_window(items: list[MeasureWindow]) -> list[ViewAssignment]:
    out: list[ViewAssignment] = []
    for item in items:
        derived = new_view_assignment(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_view_assignment(item: ViewAssignment) -> str:
    return normalize_measure_window_code(item.code)
