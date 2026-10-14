"""Schema estimates: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.group.topic_group import classify_topic_group
from acme_data.domains.streaming.topic.group.topic_policy import TopicPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaEstimateStatus(StrEnum):
    """Where a schema estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SchemaEstimate:
    """A schema estimate as the schema team keeps it."""

    code: str
    label: str
    pinned: bool
    cost: float
    dataset_id: str
    amount: float
    title: str
    ratio: float
    floor_value: float
    duration_minutes: int
    status: SchemaEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SchemaEstimateStatus) -> bool:
        match self.status:
            case SchemaEstimateStatus.NEW:
                return next_ == SchemaEstimateStatus.FAILED
            case SchemaEstimateStatus.QUEUED:
                return next_ == SchemaEstimateStatus.DONE or next_ == SchemaEstimateStatus.FAILED
            case SchemaEstimateStatus.RUNNING:
                return next_ == SchemaEstimateStatus.DONE or next_ == SchemaEstimateStatus.FAILED
            case SchemaEstimateStatus.DONE:
                return next_ == SchemaEstimateStatus.FAILED
        return False

    def move_to(self, next_: SchemaEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema estimate'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.floor_value - self.cost, 2)

    def copy(self) -> SchemaEstimate:
        return SchemaEstimate(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            cost=self.cost,
            dataset_id=self.dataset_id,
            amount=self.amount,
            title=self.title,
            ratio=self.ratio,
            floor_value=self.floor_value,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_estimate(code: str, label: str) -> SchemaEstimate:
    """Starts a schema estimate in status new."""
    return SchemaEstimate(
        code=code,
        label=label,
        pinned=False,
        cost=0.0,
        dataset_id="",
        amount=0.0,
        title="",
        ratio=0.0,
        floor_value=0.0,
        duration_minutes=0,
        status=SchemaEstimateStatus.NEW,
    )


class SchemaEstimateRule(Protocol):
    """A rule a schema estimate must pass. Check returns its problems, or none."""

    def check(self, item: SchemaEstimate) -> list[str]: ...


@dataclass
class SchemaEstimateRequiredLabelRule:
    message: str

    def check(self, item: SchemaEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaEstimateCostRangeRule:
    min: float
    max: float

    def check(self, item: SchemaEstimate) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaEstimateDatasetIdLengthRule:
    max_length: int

    def check(self, item: SchemaEstimate) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaEstimateValidator:
    """Runs every rule of a schema estimate."""

    rules: list[SchemaEstimateRule]

    def validate(self, item: SchemaEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_estimate_validator() -> SchemaEstimateValidator:
    return SchemaEstimateValidator(
        rules=[SchemaEstimateRequiredLabelRule(message="schema estimate needs an entry"), SchemaEstimateCostRangeRule(min=0.7, max=836.8), SchemaEstimateDatasetIdLengthRule(max_length=32)],
    )


class SchemaEstimateStore(Protocol):
    """Keeps schema estimates by code."""

    def find(self, code: str) -> SchemaEstimate | None: ...

    def save(self, item: SchemaEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaEstimate]: ...


@dataclass
class MemorySchemaEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaEstimate]
    order: list[str]

    def find(self, code: str) -> SchemaEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaEstimate) -> None:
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

    def list(self) -> list[SchemaEstimate]:
        out: list[SchemaEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_estimate_store() -> SchemaEstimateStore:
    return MemorySchemaEstimateStore(items={}, order=[])


@dataclass
class CachedSchemaEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaEstimateStore
    entries: dict[str, SchemaEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaEstimate]:
        return self.inner.list()


def new_cached_schema_estimate_store(
    inner: MemorySchemaEstimateStore,
    ttl: int,
    clock: Clock,
) -> SchemaEstimateStore:
    return CachedSchemaEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaEstimateQuery:
    """Selects schema estimates. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaEstimate]) -> list[SchemaEstimate]:
        matched: list[SchemaEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_estimates(store: SchemaEstimateStore, query: SchemaEstimateQuery) -> list[SchemaEstimate]:
    return query.apply(store.list())


class SchemaEstimateAdjuster(Protocol):
    """One step of the schema estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaEstimate, value: float) -> float: ...


@dataclass
class MinimumSchemaEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSchemaEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSchemaEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SchemaEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSchemaEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaEstimateEngine:
    """Runs the schema estimate steps in order and keeps a trace of each."""

    steps: list[SchemaEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaEstimate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_estimate_engine(flags: Registry) -> SchemaEstimateEngine:
    return SchemaEstimateEngine(
        steps=[MinimumSchemaEstimateAdjuster(minimum=26.8), FlaggedSchemaEstimateAdjuster(flags=flags, flag="schema-estimate-seasonal", percent=-4.6), LabelSchemaEstimateAdjuster(factors={"east": 0.9, "north": 1.2, "south": 1.22}), TieredSchemaEstimateAdjuster(bounds=[2035.0, 3556.0, 4869.0], rates=[0.83, 0.97, 1.05]), RoundingSchemaEstimateAdjuster(step=1.0)],
        trace=[],
        floor=2.1,
        ceiling=7374.7,
    )


@dataclass
class SchemaEstimateView:
    """How screens and exports show a schema estimate."""

    code: str
    label: str
    pinned: str
    cost: str
    dataset_id: str
    amount: str
    title_text: str
    ratio: str
    floor_value: str
    duration_minutes_text: str
    status_label: str


def to_schema_estimate_view(item: SchemaEstimate) -> SchemaEstimateView:
    return SchemaEstimateView(
        code=item.code,
        label=item.label,
        pinned=f"{item.pinned}",
        cost=format(item.cost, ".2f"),
        dataset_id=item.dataset_id,
        amount=format(item.amount, ".2f"),
        title_text=truncate(item.title, 80),
        ratio=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_schema_estimate_views(items: list[SchemaEstimate]) -> list[SchemaEstimateView]:
    views: list[SchemaEstimateView] = []
    for item in items:
        views.append(to_schema_estimate_view(item))
    return views


def sum_schema_estimate_view(view: SchemaEstimateView) -> float:
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount)
    parsed_ratio = float(view.ratio)
    return parsed_cost + parsed_amount + parsed_ratio


@dataclass
class SchemaEstimateReport:
    """Totals of schema estimates by label."""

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


def build_schema_estimate_report(title: str, items: list[SchemaEstimate], clock: Clock) -> SchemaEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SchemaEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaEstimateDesk:
    """Moves schema estimates through their life cycle and keeps a journal of what it did."""

    store: SchemaEstimateStore
    validator: SchemaEstimateValidator
    clock: Clock
    journal: list[str]
    engine: SchemaEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema estimate {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_schema_estimate_desk(store: SchemaEstimateStore, clock: Clock, flags: Registry) -> SchemaEstimateDesk:
    return SchemaEstimateDesk(
        store=store,
        validator=default_schema_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_estimate_engine(flags),
    )


def schema_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_topic_policies_for_estimate(items: list[TopicPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_schema_estimates_from_policy(items: list[TopicPolicy]) -> list[SchemaEstimate]:
    out: list[SchemaEstimate] = []
    for item in items:
        derived = new_schema_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_schema_estimate(item: SchemaEstimate) -> str:
    return classify_topic_group(item.projected_exposure())
