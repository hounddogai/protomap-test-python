"""Weighted query plan metrics: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedQueryPlanMetricStatus(StrEnum):
    """Where a weighted query plan metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedQueryPlanMetric:
    """A weighted query plan metric as the query plan team keeps it."""

    code: str
    title: str
    category: str
    drift: float
    job_id: str
    dataset_id: str
    column: str
    unit: str
    amount: float
    retries: int
    status: WeightedQueryPlanMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryPlanMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryPlanMetricStatus) -> bool:
        match self.status:
            case WeightedQueryPlanMetricStatus.NEW:
                return next_ == WeightedQueryPlanMetricStatus.FAILED
            case WeightedQueryPlanMetricStatus.QUEUED:
                match next_:
                    case WeightedQueryPlanMetricStatus.DONE | WeightedQueryPlanMetricStatus.FAILED:
                        return True
                return False
            case WeightedQueryPlanMetricStatus.RUNNING:
                match next_:
                    case WeightedQueryPlanMetricStatus.DONE | WeightedQueryPlanMetricStatus.FAILED:
                        return True
                return False
            case WeightedQueryPlanMetricStatus.DONE:
                match next_:
                    case WeightedQueryPlanMetricStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedQueryPlanMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query plan metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.amount + self.drift, 2)

    def copy(self) -> WeightedQueryPlanMetric:
        return WeightedQueryPlanMetric(
            code=self.code,
            title=self.title,
            category=self.category,
            drift=self.drift,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            column=self.column,
            unit=self.unit,
            amount=self.amount,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_query_plan_metric(code: str, title: str) -> WeightedQueryPlanMetric:
    """Starts a weighted query plan metric in status new."""
    return WeightedQueryPlanMetric(
        code=code,
        title=title,
        category="",
        drift=0.0,
        job_id="",
        dataset_id="",
        column="",
        unit="",
        amount=0.0,
        retries=0,
        status=WeightedQueryPlanMetricStatus.NEW,
    )


class WeightedQueryPlanMetricRule(Protocol):
    """A rule a weighted query plan metric must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQueryPlanMetric) -> list[str]: ...


@dataclass
class WeightedQueryPlanMetricAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedQueryPlanMetric) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedQueryPlanMetricRequiredCategoryRule:
    message: str

    def check(self, item: WeightedQueryPlanMetric) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryPlanMetricRequiredJobIdRule:
    message: str

    def check(self, item: WeightedQueryPlanMetric) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryPlanMetricRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQueryPlanMetric) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class WeightedQueryPlanMetricCodePrefixRule:
    prefix: str

    def check(self, item: WeightedQueryPlanMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedQueryPlanMetricValidator:
    """Runs every rule of a weighted query plan metric."""

    rules: list[WeightedQueryPlanMetricRule]

    def validate(self, item: WeightedQueryPlanMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedQueryPlanMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQueryPlanMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_query_plan_metric_validator() -> WeightedQueryPlanMetricValidator:
    return WeightedQueryPlanMetricValidator(
        rules=[WeightedQueryPlanMetricAmountRangeRule(min=3.2, max=2968.7), WeightedQueryPlanMetricRequiredCategoryRule(message="weighted query plan metric needs an entry"), WeightedQueryPlanMetricRequiredJobIdRule(message="weighted query plan metric needs a value"), WeightedQueryPlanMetricRetriesRangeRule(min=16, max=120), WeightedQueryPlanMetricCodePrefixRule(prefix="Q")],
    )


class WeightedQueryPlanMetricStore(Protocol):
    """Keeps weighted query plan metrics by code."""

    def find(self, code: str) -> WeightedQueryPlanMetric | None: ...

    def save(self, item: WeightedQueryPlanMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQueryPlanMetric]: ...


@dataclass
class MemoryWeightedQueryPlanMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQueryPlanMetric]
    order: list[str]

    def find(self, code: str) -> WeightedQueryPlanMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQueryPlanMetric) -> None:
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

    def list(self) -> list[WeightedQueryPlanMetric]:
        out: list[WeightedQueryPlanMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_query_plan_metric_store() -> WeightedQueryPlanMetricStore:
    return MemoryWeightedQueryPlanMetricStore(items={}, order=[])


@dataclass
class CachedWeightedQueryPlanMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQueryPlanMetricStore
    entries: dict[str, WeightedQueryPlanMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQueryPlanMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQueryPlanMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQueryPlanMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQueryPlanMetric]:
        return self.inner.list()


def new_cached_weighted_query_plan_metric_store(
    inner: MemoryWeightedQueryPlanMetricStore,
    ttl: int,
    clock: Clock,
) -> WeightedQueryPlanMetricStore:
    return CachedWeightedQueryPlanMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQueryPlanMetricQuery:
    """Selects weighted query plan metrics. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQueryPlanMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQueryPlanMetric]) -> list[WeightedQueryPlanMetric]:
        matched: list[WeightedQueryPlanMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_query_plan_metrics(
    store: WeightedQueryPlanMetricStore,
    query: WeightedQueryPlanMetricQuery,
) -> list[WeightedQueryPlanMetric]:
    return query.apply(store.list())


class WeightedQueryPlanMetricModifier(Protocol):
    """One step of the weighted query plan metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float: ...


@dataclass
class CategoryWeightedQueryPlanMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedWeightedQueryPlanMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedQueryPlanMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedQueryPlanMetricAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredWeightedQueryPlanMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedQueryPlanMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedQueryPlanMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedQueryPlanMetricEngine:
    """Runs the weighted query plan metric steps in order and keeps a trace of each."""

    steps: list[WeightedQueryPlanMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedQueryPlanMetric) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[WeightedQueryPlanMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_query_plan_metric_engine(flags: Registry) -> WeightedQueryPlanMetricEngine:
    return WeightedQueryPlanMetricEngine(
        steps=[CategoryWeightedQueryPlanMetricAdjuster(factors={"retail": 1.39, "online": 0.88, "west": 1.08}), FlaggedWeightedQueryPlanMetricAdjuster(flags=flags, flag="weighted-query-plan-metric-seasonal", percent=7.9), MinimumWeightedQueryPlanMetricAdjuster(minimum=14.2), WeightedQueryPlanMetricAmountOffsetAdjuster(weight=0.54), TieredWeightedQueryPlanMetricAdjuster(bounds=[1387.0, 3216.0, 4732.0, 9397.0], rates=[1.01, 1.09, 1.12, 1.01]), RoundingWeightedQueryPlanMetricAdjuster(step=1.0)],
        trace=[],
        floor=2.5,
        ceiling=91060.6,
    )


@dataclass
class WeightedQueryPlanMetricReport:
    """Totals of weighted query plan metrics by category."""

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


def build_weighted_query_plan_metric_report(
    title: str,
    items: list[WeightedQueryPlanMetric],
    clock: Clock,
) -> WeightedQueryPlanMetricReport:
    groups: dict[str, list[WeightedQueryPlanMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedQueryPlanMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return WeightedQueryPlanMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_query_plan_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8127.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8127.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_query_plan_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
