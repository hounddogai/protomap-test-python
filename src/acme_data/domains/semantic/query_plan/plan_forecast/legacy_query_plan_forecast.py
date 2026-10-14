"""Legacy query plan forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.proposal.view_proposal import ViewProposal, view_proposal_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyQueryPlanForecastStatus(StrEnum):
    """Where a legacy query plan forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyQueryPlanForecast:
    """The record of a legacy query plan forecast and its current status."""

    code: str
    title: str
    dataset_id: str
    watermark: int
    feature_name: str
    duration_minutes: int
    score: float
    margin: float
    status: LegacyQueryPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryPlanForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryPlanForecastStatus) -> bool:
        match self.status:
            case LegacyQueryPlanForecastStatus.NEW:
                match next_:
                    case LegacyQueryPlanForecastStatus.FAILED:
                        return True
                return False
            case LegacyQueryPlanForecastStatus.QUEUED:
                return next_ == LegacyQueryPlanForecastStatus.DONE
            case LegacyQueryPlanForecastStatus.RUNNING:
                match next_:
                    case LegacyQueryPlanForecastStatus.DONE:
                        return True
                return False
            case LegacyQueryPlanForecastStatus.DONE:
                return next_ == LegacyQueryPlanForecastStatus.FAILED
        return False

    def move_to(self, next_: LegacyQueryPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.score + float(self.watermark), 2)

    def copy(self) -> LegacyQueryPlanForecast:
        return LegacyQueryPlanForecast(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            feature_name=self.feature_name,
            duration_minutes=self.duration_minutes,
            score=self.score,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_query_plan_forecast(code: str, title: str) -> LegacyQueryPlanForecast:
    """Starts a legacy query plan forecast in status new."""
    return LegacyQueryPlanForecast(
        code=code,
        title=title,
        dataset_id="",
        watermark=0,
        feature_name="",
        duration_minutes=0,
        score=0.0,
        margin=0.0,
        status=LegacyQueryPlanForecastStatus.NEW,
    )


class LegacyQueryPlanForecastRule(Protocol):
    """A rule a legacy query plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryPlanForecast) -> list[str]: ...


@dataclass
class LegacyQueryPlanForecastRequiredDatasetIdRule:
    message: str

    def check(self, item: LegacyQueryPlanForecast) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryPlanForecastRequiredCodeRule:
    message: str

    def check(self, item: LegacyQueryPlanForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryPlanForecastAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: LegacyQueryPlanForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is missing"]
        return []


@dataclass
class LegacyQueryPlanForecastWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQueryPlanForecast) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class LegacyQueryPlanForecastRequiredTitleRule:
    message: str

    def check(self, item: LegacyQueryPlanForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryPlanForecastDatasetIdLengthRule:
    max_length: int

    def check(self, item: LegacyQueryPlanForecast) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryPlanForecastValidator:
    """Runs every rule of a legacy query plan forecast."""

    rules: list[LegacyQueryPlanForecastRule]

    def validate(self, item: LegacyQueryPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQueryPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_plan_forecast_validator() -> LegacyQueryPlanForecastValidator:
    return LegacyQueryPlanForecastValidator(
        rules=[LegacyQueryPlanForecastRequiredDatasetIdRule(message="legacy query plan forecast needs a value"), LegacyQueryPlanForecastRequiredCodeRule(message="legacy query plan forecast needs a value"), LegacyQueryPlanForecastAllowedFeatureNameRule(allowed=["weighted", "tiered", "batched"]), LegacyQueryPlanForecastWatermarkRangeRule(min=16, max=32), LegacyQueryPlanForecastRequiredTitleRule(message="legacy query plan forecast needs an entry"), LegacyQueryPlanForecastDatasetIdLengthRule(max_length=255)],
    )


class LegacyQueryPlanForecastStore(Protocol):
    """Keeps legacy query plan forecasts by code."""

    def find(self, code: str) -> LegacyQueryPlanForecast | None: ...

    def save(self, item: LegacyQueryPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryPlanForecast]: ...


@dataclass
class MemoryLegacyQueryPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryPlanForecast]
    order: list[str]

    def find(self, code: str) -> LegacyQueryPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryPlanForecast) -> None:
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

    def list(self) -> list[LegacyQueryPlanForecast]:
        out: list[LegacyQueryPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_plan_forecast_store() -> LegacyQueryPlanForecastStore:
    return MemoryLegacyQueryPlanForecastStore(items={}, order=[])


@dataclass
class CachedLegacyQueryPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryPlanForecastStore
    entries: dict[str, LegacyQueryPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryPlanForecast]:
        return self.inner.list()


def new_cached_legacy_query_plan_forecast_store(
    inner: MemoryLegacyQueryPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryPlanForecastStore:
    return CachedLegacyQueryPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryPlanForecastQuery:
    """Selects legacy query plan forecasts. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryPlanForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryPlanForecast]) -> list[LegacyQueryPlanForecast]:
        matched: list[LegacyQueryPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_plan_forecasts(
    store: LegacyQueryPlanForecastStore,
    query: LegacyQueryPlanForecastQuery,
) -> list[LegacyQueryPlanForecast]:
    return query.apply(store.list())


class LegacyQueryPlanForecastModifier(Protocol):
    """One step of the legacy query plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQueryPlanForecast, value: float) -> float: ...


@dataclass
class LegacyQueryPlanForecastMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: LegacyQueryPlanForecast, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredLegacyQueryPlanForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyQueryPlanForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyQueryPlanForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyQueryPlanForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyQueryPlanForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyQueryPlanForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyQueryPlanForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyQueryPlanForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyQueryPlanForecastEngine:
    """Runs the legacy query plan forecast steps in order and keeps a trace of each."""

    steps: list[LegacyQueryPlanForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyQueryPlanForecast) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyQueryPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_query_plan_forecast_engine() -> LegacyQueryPlanForecastEngine:
    return LegacyQueryPlanForecastEngine(
        steps=[LegacyQueryPlanForecastMarginOffsetAdjuster(weight=0.87), TieredLegacyQueryPlanForecastAdjuster(bounds=[3993.0, 9604.0, 9752.0], rates=[0.94, 1.05, 0.87]), MinimumLegacyQueryPlanForecastAdjuster(minimum=6.3), CapLegacyQueryPlanForecastAdjuster(cap=6885.0), RoundingLegacyQueryPlanForecastAdjuster(step=1.0)],
        trace=[],
        floor=4.8,
        ceiling=44474.6,
    )


@dataclass
class LegacyQueryPlanForecastView:
    """How screens and exports show a legacy query plan forecast."""

    code_text: str
    title: str
    dataset_id_text: str
    watermark: str
    feature_name_text: str
    duration_minutes: str
    score: str
    margin: str
    status_label: str


def to_legacy_query_plan_forecast_view(item: LegacyQueryPlanForecast) -> LegacyQueryPlanForecastView:
    return LegacyQueryPlanForecastView(
        code_text=truncate(item.code, 40),
        title=item.title,
        dataset_id_text=item.dataset_id,
        watermark=str(item.watermark),
        feature_name_text=item.feature_name,
        duration_minutes=str(item.duration_minutes),
        score=format(item.score, ".2f"),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_plan_forecast_views(items: list[LegacyQueryPlanForecast]) -> list[LegacyQueryPlanForecastView]:
    views: list[LegacyQueryPlanForecastView] = []
    for item in items:
        views.append(to_legacy_query_plan_forecast_view(item))
    return views


def sum_legacy_query_plan_forecast_view(view: LegacyQueryPlanForecastView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_score = float(view.score)
    return float(parsed_watermark) + float(parsed_duration_minutes) + parsed_score


@dataclass
class LegacyQueryPlanForecastReport:
    """Totals of legacy query plan forecasts by title."""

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


def build_legacy_query_plan_forecast_report(
    title: str,
    items: list[LegacyQueryPlanForecast],
    clock: Clock,
) -> LegacyQueryPlanForecastReport:
    groups: dict[str, list[LegacyQueryPlanForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyQueryPlanForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return LegacyQueryPlanForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_query_plan_forecast(score: float) -> str:
    """Names the band a legacy query plan forecast score falls in."""
    if score < 70.5:
        return "minimal"
    if score < 86.5:
        return "medium"
    return "critical"


def normalize_legacy_query_plan_forecast_code(code: str) -> str:
    """Puts a legacy query plan forecast code in its canonical LQPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQPF-"):
        return clean
    return f"LQPF-{clean.replace(' ', '-')}"


def merge_legacy_query_plan_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_query_plan_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65188.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65188.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_view_proposals_for_forecast(items: list[ViewProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_legacy_query_plan_forecasts_from_proposal(items: list[ViewProposal]) -> list[LegacyQueryPlanForecast]:
    out: list[LegacyQueryPlanForecast] = []
    for item in items:
        derived = new_legacy_query_plan_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_legacy_query_plan_forecast(item: LegacyQueryPlanForecast) -> float:
    return view_proposal_weight(6, True)
