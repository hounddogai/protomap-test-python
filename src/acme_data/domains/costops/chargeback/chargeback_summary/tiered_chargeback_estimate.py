"""Tiered chargeback estimates: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.agreement.adaptive_query_cost_mapping import (
    classify_adaptive_query_cost_mapping,
)
from acme_data.domains.costops.query_cost.agreement.seasonal_query_cost_agreement import SeasonalQueryCostAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredChargebackEstimateStatus(StrEnum):
    """Where a tiered chargeback estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredChargebackEstimate:
    """The record of a tiered chargeback estimate and its current status."""

    code: str
    title: str
    archived: bool
    accuracy: float
    source: str
    duration_minutes: int
    sample_rate: float
    status: TieredChargebackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredChargebackEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredChargebackEstimateStatus) -> bool:
        match self.status:
            case TieredChargebackEstimateStatus.CREATED:
                match next_:
                    case TieredChargebackEstimateStatus.VALIDATED | TieredChargebackEstimateStatus.RETIRED:
                        return True
                return False
            case TieredChargebackEstimateStatus.VALIDATED:
                return next_ == TieredChargebackEstimateStatus.RETIRED
            case TieredChargebackEstimateStatus.PUBLISHED:
                match next_:
                    case TieredChargebackEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredChargebackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered chargeback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.accuracy * float(self.duration_minutes), 2)

    def copy(self) -> TieredChargebackEstimate:
        return TieredChargebackEstimate(
            code=self.code,
            title=self.title,
            archived=self.archived,
            accuracy=self.accuracy,
            source=self.source,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_chargeback_estimate(code: str, title: str) -> TieredChargebackEstimate:
    """Starts a tiered chargeback estimate in status created."""
    return TieredChargebackEstimate(
        code=code,
        title=title,
        archived=False,
        accuracy=0.0,
        source="",
        duration_minutes=0,
        sample_rate=0.0,
        status=TieredChargebackEstimateStatus.CREATED,
    )


class TieredChargebackEstimateRule(Protocol):
    """A rule a tiered chargeback estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredChargebackEstimate) -> list[str]: ...


@dataclass
class TieredChargebackEstimateAllowedSourceRule:
    allowed: list[str]

    def check(self, item: TieredChargebackEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is inconsistent"]
        return []


@dataclass
class TieredChargebackEstimateArchivedGuardRule:
    limit: float

    def check(self, item: TieredChargebackEstimate) -> list[str]:
        if item.archived and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while archived"]
        return []


@dataclass
class TieredChargebackEstimateRequiredCodeRule:
    message: str

    def check(self, item: TieredChargebackEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredChargebackEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: TieredChargebackEstimate) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class TieredChargebackEstimateValidator:
    """Runs every rule of a tiered chargeback estimate."""

    rules: list[TieredChargebackEstimateRule]

    def validate(self, item: TieredChargebackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredChargebackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredChargebackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_chargeback_estimate_validator() -> TieredChargebackEstimateValidator:
    return TieredChargebackEstimateValidator(
        rules=[TieredChargebackEstimateAllowedSourceRule(allowed=[]), TieredChargebackEstimateArchivedGuardRule(limit=2.9), TieredChargebackEstimateRequiredCodeRule(message="tiered chargeback estimate needs this field"), TieredChargebackEstimateAccuracyRangeRule(min=4.1, max=1499.3)],
    )


class TieredChargebackEstimateStore(Protocol):
    """Keeps tiered chargeback estimates by code."""

    def find(self, code: str) -> TieredChargebackEstimate | None: ...

    def save(self, item: TieredChargebackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredChargebackEstimate]: ...


@dataclass
class MemoryTieredChargebackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredChargebackEstimate]
    order: list[str]

    def find(self, code: str) -> TieredChargebackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredChargebackEstimate) -> None:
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

    def list(self) -> list[TieredChargebackEstimate]:
        out: list[TieredChargebackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_chargeback_estimate_store() -> TieredChargebackEstimateStore:
    return MemoryTieredChargebackEstimateStore(items={}, order=[])


@dataclass
class CachedTieredChargebackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredChargebackEstimateStore
    entries: dict[str, TieredChargebackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredChargebackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredChargebackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredChargebackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredChargebackEstimate]:
        return self.inner.list()


def new_cached_tiered_chargeback_estimate_store(
    inner: MemoryTieredChargebackEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredChargebackEstimateStore:
    return CachedTieredChargebackEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredChargebackEstimateQuery:
    """Selects tiered chargeback estimates. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredChargebackEstimate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredChargebackEstimate]) -> list[TieredChargebackEstimate]:
        matched: list[TieredChargebackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_chargeback_estimates(
    store: TieredChargebackEstimateStore,
    query: TieredChargebackEstimateQuery,
) -> list[TieredChargebackEstimate]:
    return query.apply(store.list())


class TieredChargebackEstimateModifier(Protocol):
    """One step of the tiered chargeback estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float: ...


@dataclass
class FlaggedTieredChargebackEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredChargebackEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredChargebackEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredChargebackEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceTieredChargebackEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredChargebackEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredChargebackEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredChargebackEstimateEngine:
    """Runs the tiered chargeback estimate steps in order and keeps a trace of each."""

    steps: list[TieredChargebackEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredChargebackEstimate) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredChargebackEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_chargeback_estimate_engine(flags: Registry) -> TieredChargebackEstimateEngine:
    return TieredChargebackEstimateEngine(
        steps=[FlaggedTieredChargebackEstimateAdjuster(flags=flags, flag="tiered-chargeback-estimate-batched", percent=-10.0), TieredTieredChargebackEstimateAdjuster(bounds=[2160.0, 4761.0, 5546.0, 8709.0], rates=[1.04, 1.12, 1.01, 0.9]), RoundingTieredChargebackEstimateAdjuster(step=0.1), PercentTieredChargebackEstimateAdjuster(percent=-2.3), SourceTieredChargebackEstimateAdjuster(factors={"east": 0.89, "online": 1.04, "north": 1.37}), CapTieredChargebackEstimateAdjuster(cap=13262.0)],
        trace=[],
        floor=3.7,
        ceiling=23895.1,
    )


@dataclass
class TieredChargebackEstimateView:
    """How screens and exports show a tiered chargeback estimate."""

    code_text: str
    title_text: str
    archived_text: str
    accuracy: str
    source: str
    duration_minutes: str
    sample_rate: str
    status_label: str


def to_tiered_chargeback_estimate_view(item: TieredChargebackEstimate) -> TieredChargebackEstimateView:
    return TieredChargebackEstimateView(
        code_text=item.code,
        title_text=item.title,
        archived_text=f"{item.archived}",
        accuracy=format(item.accuracy, ".2f"),
        source=item.source,
        duration_minutes=str(item.duration_minutes),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_chargeback_estimate_views(
    items: list[TieredChargebackEstimate],
) -> list[TieredChargebackEstimateView]:
    views: list[TieredChargebackEstimateView] = []
    for item in items:
        views.append(to_tiered_chargeback_estimate_view(item))
    return views


def sum_tiered_chargeback_estimate_view(view: TieredChargebackEstimateView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_accuracy + float(parsed_duration_minutes) + parsed_sample_rate


@dataclass
class TieredChargebackEstimateReport:
    """Totals of tiered chargeback estimates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_chargeback_estimate_report(
    title: str,
    items: list[TieredChargebackEstimate],
    clock: Clock,
) -> TieredChargebackEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredChargebackEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_tiered_chargeback_estimate_code(code: str) -> str:
    """Puts a tiered chargeback estimate code in its canonical TCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCE-"):
        return clean
    return f"TCE-{clean.replace(' ', '-')}"


def tiered_chargeback_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57790.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57790.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_query_cost_agreements_for_estimate(
    items: list[SeasonalQueryCostAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_tiered_chargeback_estimates_from_agreement(
    items: list[SeasonalQueryCostAgreement],
) -> list[TieredChargebackEstimate]:
    out: list[TieredChargebackEstimate] = []
    for item in items:
        derived = new_tiered_chargeback_estimate(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_tiered_chargeback_estimate(item: TieredChargebackEstimate) -> str:
    return classify_adaptive_query_cost_mapping(item.adjusted_load())
