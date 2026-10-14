"""Capped partition plan forecasts: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedPartitionPlanForecastStatus(StrEnum):
    """Where a capped partition plan forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedPartitionPlanForecast:
    """One capped partition plan forecast, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    freshness_hours: int
    owner_id: str
    budget: float
    status: CappedPartitionPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPartitionPlanForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedPartitionPlanForecastStatus) -> bool:
        match self.status:
            case CappedPartitionPlanForecastStatus.REQUESTED:
                match next_:
                    case CappedPartitionPlanForecastStatus.EXPIRED:
                        return True
                return False
            case CappedPartitionPlanForecastStatus.GRANTED:
                match next_:
                    case CappedPartitionPlanForecastStatus.EXPIRED:
                        return True
                return False
            case CappedPartitionPlanForecastStatus.REVOKED:
                match next_:
                    case CappedPartitionPlanForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedPartitionPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped partition plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'capped partition plan forecast'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.revision) * float(self.freshness_hours), 2)

    def copy(self) -> CappedPartitionPlanForecast:
        return CappedPartitionPlanForecast(
            code=self.code,
            label=self.label,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_partition_plan_forecast(code: str, label: str) -> CappedPartitionPlanForecast:
    """Starts a capped partition plan forecast in status requested."""
    return CappedPartitionPlanForecast(
        code=code,
        label=label,
        revision=0,
        freshness_hours=0,
        owner_id="",
        budget=0.0,
        status=CappedPartitionPlanForecastStatus.REQUESTED,
    )


class CappedPartitionPlanForecastRule(Protocol):
    """A rule a capped partition plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: CappedPartitionPlanForecast) -> list[str]: ...


@dataclass
class CappedPartitionPlanForecastBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CappedPartitionPlanForecast) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedPartitionPlanForecastRequiredLabelRule:
    message: str

    def check(self, item: CappedPartitionPlanForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanForecastAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedPartitionPlanForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class CappedPartitionPlanForecastLabelLengthRule:
    max_length: int

    def check(self, item: CappedPartitionPlanForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPartitionPlanForecastCodeLengthRule:
    max_length: int

    def check(self, item: CappedPartitionPlanForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedPartitionPlanForecastValidator:
    """Runs every rule of a capped partition plan forecast."""

    rules: list[CappedPartitionPlanForecastRule]

    def validate(self, item: CappedPartitionPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedPartitionPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPartitionPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_partition_plan_forecast_validator() -> CappedPartitionPlanForecastValidator:
    return CappedPartitionPlanForecastValidator(
        rules=[CappedPartitionPlanForecastBudgetRangeRule(min=2.7, max=1716.1), CappedPartitionPlanForecastRequiredLabelRule(message="capped partition plan forecast needs this field"), CappedPartitionPlanForecastAllowedLabelRule(allowed=["tiered", "adaptive"]), CappedPartitionPlanForecastLabelLengthRule(max_length=86400), CappedPartitionPlanForecastCodeLengthRule(max_length=64)],
    )


class CappedPartitionPlanForecastStore(Protocol):
    """Keeps capped partition plan forecasts by code."""

    def find(self, code: str) -> CappedPartitionPlanForecast | None: ...

    def save(self, item: CappedPartitionPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPartitionPlanForecast]: ...


@dataclass
class MemoryCappedPartitionPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPartitionPlanForecast]
    order: list[str]

    def find(self, code: str) -> CappedPartitionPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPartitionPlanForecast) -> None:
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

    def list(self) -> list[CappedPartitionPlanForecast]:
        out: list[CappedPartitionPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_partition_plan_forecast_store() -> CappedPartitionPlanForecastStore:
    return MemoryCappedPartitionPlanForecastStore(items={}, order=[])


@dataclass
class CachedCappedPartitionPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPartitionPlanForecastStore
    entries: dict[str, CappedPartitionPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPartitionPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPartitionPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPartitionPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPartitionPlanForecast]:
        return self.inner.list()


def new_cached_capped_partition_plan_forecast_store(
    inner: MemoryCappedPartitionPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> CappedPartitionPlanForecastStore:
    return CachedCappedPartitionPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPartitionPlanForecastQuery:
    """Selects capped partition plan forecasts. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPartitionPlanForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPartitionPlanForecast]) -> list[CappedPartitionPlanForecast]:
        matched: list[CappedPartitionPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_partition_plan_forecasts(
    store: CappedPartitionPlanForecastStore,
    query: CappedPartitionPlanForecastQuery,
) -> list[CappedPartitionPlanForecast]:
    return query.apply(store.list())


class CappedPartitionPlanForecastFactor(Protocol):
    """One step of the capped partition plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedPartitionPlanForecast, value: float) -> float: ...


@dataclass
class FlaggedCappedPartitionPlanForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedPartitionPlanForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedPartitionPlanForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedPartitionPlanForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelCappedPartitionPlanForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedPartitionPlanForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedPartitionPlanForecastEngine:
    """Runs the capped partition plan forecast steps in order and keeps a trace of each."""

    steps: list[CappedPartitionPlanForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedPartitionPlanForecast) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedPartitionPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_partition_plan_forecast_engine(flags: Registry) -> CappedPartitionPlanForecastEngine:
    return CappedPartitionPlanForecastEngine(
        steps=[FlaggedCappedPartitionPlanForecastAdjuster(flags=flags, flag="capped-partition-plan-forecast-scheduled", percent=5.8), RoundingCappedPartitionPlanForecastAdjuster(step=1.0), LabelCappedPartitionPlanForecastAdjuster(factors={"retail": 1.02, "north": 1.0, "east": 1.07})],
        trace=[],
        floor=3.6,
        ceiling=27491.3,
    )


@dataclass
class CappedPartitionPlanForecastView:
    """How screens and exports show a capped partition plan forecast."""

    code: str
    label: str
    revision_text: str
    freshness_hours: str
    owner_id_text: str
    budget: str
    status_label: str


def to_capped_partition_plan_forecast_view(item: CappedPartitionPlanForecast) -> CappedPartitionPlanForecastView:
    return CappedPartitionPlanForecastView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 40),
        revision_text=str(item.revision),
        freshness_hours=str(item.freshness_hours),
        owner_id_text=item.owner_id,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_partition_plan_forecast_views(
    items: list[CappedPartitionPlanForecast],
) -> list[CappedPartitionPlanForecastView]:
    views: list[CappedPartitionPlanForecastView] = []
    for item in items:
        views.append(to_capped_partition_plan_forecast_view(item))
    return views


def sum_capped_partition_plan_forecast_view(view: CappedPartitionPlanForecastView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_budget = float(view.budget)
    return float(parsed_revision) + float(parsed_freshness_hours) + parsed_budget


@dataclass
class CappedPartitionPlanForecastReport:
    """Totals of capped partition plan forecasts by label."""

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


def build_capped_partition_plan_forecast_report(
    title: str,
    items: list[CappedPartitionPlanForecast],
    clock: Clock,
) -> CappedPartitionPlanForecastReport:
    groups: dict[str, list[CappedPartitionPlanForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedPartitionPlanForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CappedPartitionPlanForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_partition_plan_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def capped_partition_plan_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_partition_plan_forecast_code(code: str) -> str:
    """Puts a capped partition plan forecast code in its canonical CPPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CPPF-"):
        return clean
    return f"CPPF-{clean.replace(' ', '-')}"
