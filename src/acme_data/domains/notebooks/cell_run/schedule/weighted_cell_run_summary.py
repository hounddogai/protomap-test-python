"""Weighted cell run summaries: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedCellRunSummaryStatus(StrEnum):
    """Where a weighted cell run summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCellRunSummary:
    """A weighted cell run summary. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    phone: str
    description: str
    status: WeightedCellRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunSummaryStatus) -> bool:
        match self.status:
            case WeightedCellRunSummaryStatus.PLANNED:
                return next_ == WeightedCellRunSummaryStatus.IN_PROGRESS or next_ == WeightedCellRunSummaryStatus.CANCELLED
            case WeightedCellRunSummaryStatus.SCHEDULED:
                return next_ == WeightedCellRunSummaryStatus.IN_PROGRESS
            case WeightedCellRunSummaryStatus.IN_PROGRESS:
                return next_ == WeightedCellRunSummaryStatus.COMPLETED or next_ == WeightedCellRunSummaryStatus.CANCELLED
            case WeightedCellRunSummaryStatus.COMPLETED:
                match next_:
                    case WeightedCellRunSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCellRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> WeightedCellRunSummary:
        return WeightedCellRunSummary(
            code=self.code,
            title=self.title,
            score=self.score,
            phone=self.phone,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_cell_run_summary(code: str, title: str) -> WeightedCellRunSummary:
    """Starts a weighted cell run summary in status planned."""
    return WeightedCellRunSummary(
        code=code,
        title=title,
        score=0.0,
        phone="",
        description="",
        status=WeightedCellRunSummaryStatus.PLANNED,
    )


class WeightedCellRunSummaryRule(Protocol):
    """A rule a weighted cell run summary must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunSummary) -> list[str]: ...


@dataclass
class WeightedCellRunSummaryCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunSummaryAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: WeightedCellRunSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class WeightedCellRunSummaryRequiredCodeRule:
    message: str

    def check(self, item: WeightedCellRunSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunSummaryRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedCellRunSummary) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunSummaryRequiredTitleRule:
    message: str

    def check(self, item: WeightedCellRunSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunSummaryValidator:
    """Runs every rule of a weighted cell run summary."""

    rules: list[WeightedCellRunSummaryRule]

    def validate(self, item: WeightedCellRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCellRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_summary_validator() -> WeightedCellRunSummaryValidator:
    return WeightedCellRunSummaryValidator(
        rules=[WeightedCellRunSummaryCodeLengthRule(max_length=120), WeightedCellRunSummaryAllowedPhoneRule(allowed=["primary", "regional", "fallback"]), WeightedCellRunSummaryRequiredCodeRule(message="weighted cell run summary needs an entry"), WeightedCellRunSummaryRequiredDescriptionRule(message="weighted cell run summary needs this field"), WeightedCellRunSummaryRequiredTitleRule(message="weighted cell run summary needs an entry")],
    )


class WeightedCellRunSummaryStore(Protocol):
    """Keeps weighted cell run summaries by code."""

    def find(self, code: str) -> WeightedCellRunSummary | None: ...

    def save(self, item: WeightedCellRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCellRunSummary]: ...


@dataclass
class MemoryWeightedCellRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCellRunSummary]
    order: list[str]

    def find(self, code: str) -> WeightedCellRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCellRunSummary) -> None:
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

    def list(self) -> list[WeightedCellRunSummary]:
        out: list[WeightedCellRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cell_run_summary_store() -> WeightedCellRunSummaryStore:
    return MemoryWeightedCellRunSummaryStore(items={}, order=[])


@dataclass
class CachedWeightedCellRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCellRunSummaryStore
    entries: dict[str, WeightedCellRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCellRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCellRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCellRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCellRunSummary]:
        return self.inner.list()


def new_cached_weighted_cell_run_summary_store(
    inner: MemoryWeightedCellRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> WeightedCellRunSummaryStore:
    return CachedWeightedCellRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCellRunSummaryQuery:
    """Selects weighted cell run summaries. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCellRunSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCellRunSummary]) -> list[WeightedCellRunSummary]:
        matched: list[WeightedCellRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cell_run_summaries(
    store: WeightedCellRunSummaryStore,
    query: WeightedCellRunSummaryQuery,
) -> list[WeightedCellRunSummary]:
    return query.apply(store.list())


class WeightedCellRunSummaryFactor(Protocol):
    """One step of the weighted cell run summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float: ...


@dataclass
class WeightedCellRunSummaryScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumWeightedCellRunSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedCellRunSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedCellRunSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedCellRunSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleWeightedCellRunSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedCellRunSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedCellRunSummaryEngine:
    """Runs the weighted cell run summary steps in order and keeps a trace of each."""

    steps: list[WeightedCellRunSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedCellRunSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCellRunSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_cell_run_summary_engine() -> WeightedCellRunSummaryEngine:
    return WeightedCellRunSummaryEngine(
        steps=[WeightedCellRunSummaryScoreOffsetAdjuster(weight=1.05), MinimumWeightedCellRunSummaryAdjuster(minimum=30.4), TieredWeightedCellRunSummaryAdjuster(bounds=[3777.0, 6907.0], rates=[1.18, 1.08]), RoundingWeightedCellRunSummaryAdjuster(step=1.0), PercentWeightedCellRunSummaryAdjuster(percent=-6.7), TitleWeightedCellRunSummaryAdjuster(factors={"south": 0.88, "north": 1.28, "online": 1.1})],
        trace=[],
        floor=5.0,
        ceiling=50889.1,
    )


@dataclass
class WeightedCellRunSummaryView:
    """How screens and exports show a weighted cell run summary."""

    code: str
    title: str
    score_text: str
    phone: str
    description_text: str
    status_label: str


def to_weighted_cell_run_summary_view(item: WeightedCellRunSummary) -> WeightedCellRunSummaryView:
    return WeightedCellRunSummaryView(
        code=item.code,
        title=truncate(item.title, 64),
        score_text=format(item.score, ".2f"),
        phone=truncate(item.phone, 80),
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cell_run_summary_views(items: list[WeightedCellRunSummary]) -> list[WeightedCellRunSummaryView]:
    views: list[WeightedCellRunSummaryView] = []
    for item in items:
        views.append(to_weighted_cell_run_summary_view(item))
    return views


def sum_weighted_cell_run_summary_view(view: WeightedCellRunSummaryView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class WeightedCellRunSummaryReport:
    """Totals of weighted cell run summaries by title."""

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


def build_weighted_cell_run_summary_report(
    title: str,
    items: list[WeightedCellRunSummary],
    clock: Clock,
) -> WeightedCellRunSummaryReport:
    groups: dict[str, list[WeightedCellRunSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedCellRunSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return WeightedCellRunSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_cell_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cell-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_cell_run_summary_code(code: str) -> str:
    """Puts a weighted cell run summary code in its canonical WCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCRS-"):
        return clean
    return f"WCRS-{clean.replace(' ', '-')}"


def weighted_cell_run_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def weighted_cell_run_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54172.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54172.0:
            break
        spent += amount
        accepted += 1
    return accepted
