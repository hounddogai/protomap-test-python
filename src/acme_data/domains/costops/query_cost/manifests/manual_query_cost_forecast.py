"""Manual query cost forecasts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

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


class ManualQueryCostForecastStatus(StrEnum):
    """Where a manual query cost forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualQueryCostForecast:
    """The record of a manual query cost forecast and its current status."""

    code: str
    title: str
    budget: float
    discount: float
    checksum: str
    weight: float
    status: ManualQueryCostForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryCostForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualQueryCostForecastStatus) -> bool:
        match self.status:
            case ManualQueryCostForecastStatus.PROPOSED:
                return next_ == ManualQueryCostForecastStatus.APPROVED or next_ == ManualQueryCostForecastStatus.WITHDRAWN
            case ManualQueryCostForecastStatus.APPROVED:
                match next_:
                    case ManualQueryCostForecastStatus.REJECTED | ManualQueryCostForecastStatus.WITHDRAWN:
                        return True
                return False
            case ManualQueryCostForecastStatus.REJECTED:
                return next_ == ManualQueryCostForecastStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualQueryCostForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query cost forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.weight - self.discount, 2)

    def copy(self) -> ManualQueryCostForecast:
        return ManualQueryCostForecast(
            code=self.code,
            title=self.title,
            budget=self.budget,
            discount=self.discount,
            checksum=self.checksum,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_query_cost_forecast(code: str, title: str) -> ManualQueryCostForecast:
    """Starts a manual query cost forecast in status proposed."""
    return ManualQueryCostForecast(
        code=code,
        title=title,
        budget=0.0,
        discount=0.0,
        checksum="",
        weight=0.0,
        status=ManualQueryCostForecastStatus.PROPOSED,
    )


class ManualQueryCostForecastRule(Protocol):
    """A rule a manual query cost forecast must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryCostForecast) -> list[str]: ...


@dataclass
class ManualQueryCostForecastAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ManualQueryCostForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is not allowed"]
        return []


@dataclass
class ManualQueryCostForecastRequiredCodeRule:
    message: str

    def check(self, item: ManualQueryCostForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostForecastChecksumLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostForecastCodeLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostForecastTitleLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostForecastValidator:
    """Runs every rule of a manual query cost forecast."""

    rules: list[ManualQueryCostForecastRule]

    def validate(self, item: ManualQueryCostForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualQueryCostForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryCostForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_cost_forecast_validator() -> ManualQueryCostForecastValidator:
    return ManualQueryCostForecastValidator(
        rules=[ManualQueryCostForecastAllowedChecksumRule(allowed=[]), ManualQueryCostForecastRequiredCodeRule(message="manual query cost forecast needs this field"), ManualQueryCostForecastChecksumLengthRule(max_length=3600), ManualQueryCostForecastCodeLengthRule(max_length=120), ManualQueryCostForecastTitleLengthRule(max_length=255)],
    )


class ManualQueryCostForecastStore(Protocol):
    """Keeps manual query cost forecasts by code."""

    def find(self, code: str) -> ManualQueryCostForecast | None: ...

    def save(self, item: ManualQueryCostForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryCostForecast]: ...


@dataclass
class MemoryManualQueryCostForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryCostForecast]
    order: list[str]

    def find(self, code: str) -> ManualQueryCostForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryCostForecast) -> None:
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

    def list(self) -> list[ManualQueryCostForecast]:
        out: list[ManualQueryCostForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_cost_forecast_store() -> ManualQueryCostForecastStore:
    return MemoryManualQueryCostForecastStore(items={}, order=[])


@dataclass
class CachedManualQueryCostForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryCostForecastStore
    entries: dict[str, ManualQueryCostForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryCostForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryCostForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryCostForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryCostForecast]:
        return self.inner.list()


def new_cached_manual_query_cost_forecast_store(
    inner: MemoryManualQueryCostForecastStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryCostForecastStore:
    return CachedManualQueryCostForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryCostForecastQuery:
    """Selects manual query cost forecasts. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryCostForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryCostForecast]) -> list[ManualQueryCostForecast]:
        matched: list[ManualQueryCostForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_cost_forecasts(
    store: ManualQueryCostForecastStore,
    query: ManualQueryCostForecastQuery,
) -> list[ManualQueryCostForecast]:
    return query.apply(store.list())


class ManualQueryCostForecastAdjuster(Protocol):
    """One step of the manual query cost forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float: ...


@dataclass
class FlaggedManualQueryCostForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualQueryCostForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualQueryCostForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualQueryCostForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleManualQueryCostForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualQueryCostForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQueryCostForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualQueryCostForecastEngine:
    """Runs the manual query cost forecast steps in order and keeps a trace of each."""

    steps: list[ManualQueryCostForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualQueryCostForecast) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQueryCostForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_query_cost_forecast_engine(flags: Registry) -> ManualQueryCostForecastEngine:
    return ManualQueryCostForecastEngine(
        steps=[FlaggedManualQueryCostForecastAdjuster(flags=flags, flag="manual-query-cost-forecast-strict", percent=6.2), MinimumManualQueryCostForecastAdjuster(minimum=48.7), CapManualQueryCostForecastAdjuster(cap=13182.0), PercentManualQueryCostForecastAdjuster(percent=15.1), TitleManualQueryCostForecastAdjuster(factors={"retail": 0.71, "online": 0.74}), RoundingManualQueryCostForecastAdjuster(step=0.5)],
        trace=[],
        floor=3.6,
        ceiling=97811.4,
    )


@dataclass
class ManualQueryCostForecastView:
    """How screens and exports show a manual query cost forecast."""

    code: str
    title_text: str
    budget: str
    discount: str
    checksum_text: str
    weight: str
    status_label: str


def to_manual_query_cost_forecast_view(item: ManualQueryCostForecast) -> ManualQueryCostForecastView:
    return ManualQueryCostForecastView(
        code=item.code,
        title_text=item.title,
        budget=format(item.budget, ".2f"),
        discount=format(item.discount, ".2f"),
        checksum_text=item.checksum,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_query_cost_forecast_views(items: list[ManualQueryCostForecast]) -> list[ManualQueryCostForecastView]:
    views: list[ManualQueryCostForecastView] = []
    for item in items:
        views.append(to_manual_query_cost_forecast_view(item))
    return views


def sum_manual_query_cost_forecast_view(view: ManualQueryCostForecastView) -> float:
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    parsed_weight = float(view.weight)
    return parsed_budget + parsed_discount + parsed_weight


@dataclass
class ManualQueryCostForecastReport:
    """Totals of manual query cost forecasts by title."""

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


def build_manual_query_cost_forecast_report(
    title: str,
    items: list[ManualQueryCostForecast],
    clock: Clock,
) -> ManualQueryCostForecastReport:
    groups: dict[str, list[ManualQueryCostForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualQueryCostForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ManualQueryCostForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualQueryCostForecastWorkflow:
    """Moves manual query cost forecasts through their life cycle and keeps a journal of what it did."""

    store: ManualQueryCostForecastStore
    validator: ManualQueryCostForecastValidator
    clock: Clock
    journal: list[str]
    engine: ManualQueryCostForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQueryCostForecastStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQueryCostForecastStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_query_cost_forecast_workflow(
    store: ManualQueryCostForecastStore,
    clock: Clock,
    flags: Registry,
) -> ManualQueryCostForecastWorkflow:
    return ManualQueryCostForecastWorkflow(
        store=store,
        validator=default_manual_query_cost_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_query_cost_forecast_engine(flags),
    )


def merge_manual_query_cost_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_query_cost_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86290.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86290.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_query_cost_forecast_code(code: str) -> str:
    """Puts a manual query cost forecast code in its canonical MQCF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQCF-"):
        return clean
    return f"MQCF-{clean.replace(' ', '-')}"
