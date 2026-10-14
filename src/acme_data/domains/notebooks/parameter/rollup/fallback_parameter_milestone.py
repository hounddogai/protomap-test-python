"""Fallback parameter milestones: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackParameterMilestoneStatus(StrEnum):
    """Where a fallback parameter milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackParameterMilestone:
    """One fallback parameter milestone, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    timezone: str
    batch_size: int
    description: str
    quantity: int
    maximum: float
    status: FallbackParameterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterMilestoneStatus) -> bool:
        match self.status:
            case FallbackParameterMilestoneStatus.CREATED:
                return next_ == FallbackParameterMilestoneStatus.PUBLISHED
            case FallbackParameterMilestoneStatus.VALIDATED:
                return next_ == FallbackParameterMilestoneStatus.RETIRED
            case FallbackParameterMilestoneStatus.PUBLISHED:
                return next_ == FallbackParameterMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: FallbackParameterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.maximum - float(self.batch_size), 2)

    def copy(self) -> FallbackParameterMilestone:
        return FallbackParameterMilestone(
            code=self.code,
            title=self.title,
            summary=self.summary,
            timezone=self.timezone,
            batch_size=self.batch_size,
            description=self.description,
            quantity=self.quantity,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_parameter_milestone(code: str, title: str) -> FallbackParameterMilestone:
    """Starts a fallback parameter milestone in status created."""
    return FallbackParameterMilestone(
        code=code,
        title=title,
        summary="",
        timezone="",
        batch_size=0,
        description="",
        quantity=0,
        maximum=0.0,
        status=FallbackParameterMilestoneStatus.CREATED,
    )


class FallbackParameterMilestoneRule(Protocol):
    """A rule a fallback parameter milestone must pass. Check returns its problems, or none."""

    def check(self, item: FallbackParameterMilestone) -> list[str]: ...


@dataclass
class FallbackParameterMilestoneRequiredSummaryRule:
    message: str

    def check(self, item: FallbackParameterMilestone) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackParameterMilestoneMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackParameterMilestone) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FallbackParameterMilestoneTimezoneLengthRule:
    max_length: int

    def check(self, item: FallbackParameterMilestone) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterMilestoneSummaryLengthRule:
    max_length: int

    def check(self, item: FallbackParameterMilestone) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackParameterMilestoneBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackParameterMilestone) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class FallbackParameterMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: FallbackParameterMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackParameterMilestoneValidator:
    """Runs every rule of a fallback parameter milestone."""

    rules: list[FallbackParameterMilestoneRule]

    def validate(self, item: FallbackParameterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackParameterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackParameterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_parameter_milestone_validator() -> FallbackParameterMilestoneValidator:
    return FallbackParameterMilestoneValidator(
        rules=[FallbackParameterMilestoneRequiredSummaryRule(message="fallback parameter milestone needs this field"), FallbackParameterMilestoneMaximumRangeRule(min=5.6, max=1808.4), FallbackParameterMilestoneTimezoneLengthRule(max_length=86400), FallbackParameterMilestoneSummaryLengthRule(max_length=64), FallbackParameterMilestoneBatchSizeRangeRule(min=80, max=1000), FallbackParameterMilestoneCodePrefixRule(prefix="OPS")],
    )


class FallbackParameterMilestoneStore(Protocol):
    """Keeps fallback parameter milestones by code."""

    def find(self, code: str) -> FallbackParameterMilestone | None: ...

    def save(self, item: FallbackParameterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterMilestone]: ...


@dataclass
class MemoryFallbackParameterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterMilestone]
    order: list[str]

    def find(self, code: str) -> FallbackParameterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterMilestone) -> None:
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

    def list(self) -> list[FallbackParameterMilestone]:
        out: list[FallbackParameterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_milestone_store() -> FallbackParameterMilestoneStore:
    return MemoryFallbackParameterMilestoneStore(items={}, order=[])


@dataclass
class CachedFallbackParameterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterMilestoneStore
    entries: dict[str, FallbackParameterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterMilestone]:
        return self.inner.list()


def new_cached_fallback_parameter_milestone_store(
    inner: MemoryFallbackParameterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterMilestoneStore:
    return CachedFallbackParameterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterMilestoneQuery:
    """Selects fallback parameter milestones. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterMilestone]) -> list[FallbackParameterMilestone]:
        matched: list[FallbackParameterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_milestones(
    store: FallbackParameterMilestoneStore,
    query: FallbackParameterMilestoneQuery,
) -> list[FallbackParameterMilestone]:
    return query.apply(store.list())


class FallbackParameterMilestoneStep(Protocol):
    """One step of the fallback parameter milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackParameterMilestone, value: float) -> float: ...


@dataclass
class FlaggedFallbackParameterMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackParameterMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackParameterMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackParameterMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackParameterMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackParameterMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackParameterMilestoneBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: FallbackParameterMilestone, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class FallbackParameterMilestoneEngine:
    """Runs the fallback parameter milestone steps in order and keeps a trace of each."""

    steps: list[FallbackParameterMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackParameterMilestone) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackParameterMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_parameter_milestone_engine(flags: Registry) -> FallbackParameterMilestoneEngine:
    return FallbackParameterMilestoneEngine(
        steps=[FlaggedFallbackParameterMilestoneAdjuster(flags=flags, flag="fallback-parameter-milestone-tiered", percent=-6.9), TieredFallbackParameterMilestoneAdjuster(bounds=[527.0, 647.0, 4033.0], rates=[0.86, 0.9, 0.81]), CapFallbackParameterMilestoneAdjuster(cap=10984.0), FallbackParameterMilestoneBatchSizeOffsetAdjuster(weight=0.38)],
        trace=[],
        floor=1.4,
        ceiling=78849.3,
    )


@dataclass
class FallbackParameterMilestoneView:
    """How screens and exports show a fallback parameter milestone."""

    code_text: str
    title: str
    summary_text: str
    timezone: str
    batch_size: str
    description: str
    quantity: str
    maximum_text: str
    status_label: str


def to_fallback_parameter_milestone_view(item: FallbackParameterMilestone) -> FallbackParameterMilestoneView:
    return FallbackParameterMilestoneView(
        code_text=truncate(item.code, 80),
        title=truncate(item.title, 80),
        summary_text=item.summary,
        timezone=item.timezone,
        batch_size=str(item.batch_size),
        description=item.description,
        quantity=str(item.quantity),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_parameter_milestone_views(
    items: list[FallbackParameterMilestone],
) -> list[FallbackParameterMilestoneView]:
    views: list[FallbackParameterMilestoneView] = []
    for item in items:
        views.append(to_fallback_parameter_milestone_view(item))
    return views


def sum_fallback_parameter_milestone_view(view: FallbackParameterMilestoneView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_quantity = int(view.quantity)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_batch_size) + float(parsed_quantity) + parsed_maximum


@dataclass
class FallbackParameterMilestoneReport:
    """Totals of fallback parameter milestones by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_fallback_parameter_milestone_report(
    title: str,
    items: list[FallbackParameterMilestone],
    clock: Clock,
) -> FallbackParameterMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackParameterMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_parameter_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def fallback_parameter_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_parameter_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_parameter_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
