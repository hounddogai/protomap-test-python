"""Query plan templates: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanTemplateStatus(StrEnum):
    """Where a query plan template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanTemplate:
    """One query plan template, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    minimum: float
    notes: str
    status: QueryPlanTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanTemplateStatus) -> bool:
        match self.status:
            case QueryPlanTemplateStatus.NEW:
                return next_ == QueryPlanTemplateStatus.RUNNING
            case QueryPlanTemplateStatus.QUEUED:
                return next_ == QueryPlanTemplateStatus.RUNNING or next_ == QueryPlanTemplateStatus.DONE
            case QueryPlanTemplateStatus.RUNNING:
                match next_:
                    case QueryPlanTemplateStatus.FAILED:
                        return True
                return False
            case QueryPlanTemplateStatus.DONE:
                return next_ == QueryPlanTemplateStatus.FAILED
        return False

    def move_to(self, next_: QueryPlanTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'query plan template'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.revision) + self.minimum, 2)

    def copy(self) -> QueryPlanTemplate:
        return QueryPlanTemplate(
            code=self.code,
            label=self.label,
            revision=self.revision,
            minimum=self.minimum,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_template(code: str, label: str) -> QueryPlanTemplate:
    """Starts a query plan template in status new."""
    return QueryPlanTemplate(
        code=code,
        label=label,
        revision=0,
        minimum=0.0,
        notes="",
        status=QueryPlanTemplateStatus.NEW,
    )


class QueryPlanTemplateRule(Protocol):
    """A rule a query plan template must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanTemplate) -> list[str]: ...


@dataclass
class QueryPlanTemplateCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanTemplateCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanTemplateRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanTemplateRequiredLabelRule:
    message: str

    def check(self, item: QueryPlanTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanTemplateLabelLengthRule:
    max_length: int

    def check(self, item: QueryPlanTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanTemplateRequiredNotesRule:
    message: str

    def check(self, item: QueryPlanTemplate) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanTemplateValidator:
    """Runs every rule of a query plan template."""

    rules: list[QueryPlanTemplateRule]

    def validate(self, item: QueryPlanTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_template_validator() -> QueryPlanTemplateValidator:
    return QueryPlanTemplateValidator(
        rules=[QueryPlanTemplateCodeLengthRule(max_length=16), QueryPlanTemplateCodePrefixRule(prefix="X"), QueryPlanTemplateRequiredCodeRule(message="query plan template needs this field"), QueryPlanTemplateRequiredLabelRule(message="query plan template needs an entry"), QueryPlanTemplateLabelLengthRule(max_length=1000), QueryPlanTemplateRequiredNotesRule(message="query plan template needs this field")],
    )


class QueryPlanTemplateStore(Protocol):
    """Keeps query plan templates by code."""

    def find(self, code: str) -> QueryPlanTemplate | None: ...

    def save(self, item: QueryPlanTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanTemplate]: ...


@dataclass
class MemoryQueryPlanTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanTemplate]
    order: list[str]

    def find(self, code: str) -> QueryPlanTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanTemplate) -> None:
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

    def list(self) -> list[QueryPlanTemplate]:
        out: list[QueryPlanTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_template_store() -> QueryPlanTemplateStore:
    return MemoryQueryPlanTemplateStore(items={}, order=[])


@dataclass
class CachedQueryPlanTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanTemplateStore
    entries: dict[str, QueryPlanTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanTemplate]:
        return self.inner.list()


def new_cached_query_plan_template_store(
    inner: MemoryQueryPlanTemplateStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanTemplateStore:
    return CachedQueryPlanTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanTemplateQuery:
    """Selects query plan templates. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanTemplate]) -> list[QueryPlanTemplate]:
        matched: list[QueryPlanTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_templates(
    store: QueryPlanTemplateStore,
    query: QueryPlanTemplateQuery,
) -> list[QueryPlanTemplate]:
    return query.apply(store.list())


class QueryPlanTemplateAdjuster(Protocol):
    """One step of the query plan template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanTemplate, value: float) -> float: ...


@dataclass
class PercentQueryPlanTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapQueryPlanTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanTemplateMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: QueryPlanTemplate, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingQueryPlanTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanTemplateEngine:
    """Runs the query plan template steps in order and keeps a trace of each."""

    steps: list[QueryPlanTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanTemplate) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_template_engine() -> QueryPlanTemplateEngine:
    return QueryPlanTemplateEngine(
        steps=[PercentQueryPlanTemplateAdjuster(percent=-4.8), TieredQueryPlanTemplateAdjuster(bounds=[81.0, 2624.0, 3357.0, 7597.0], rates=[1.03, 0.8, 0.92, 1.01]), CapQueryPlanTemplateAdjuster(cap=12720.0), QueryPlanTemplateMinimumOffsetAdjuster(weight=0.68), RoundingQueryPlanTemplateAdjuster(step=5.0)],
        trace=[],
        floor=3.2,
        ceiling=41143.1,
    )


@dataclass
class QueryPlanTemplateReport:
    """Totals of query plan templates by label."""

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


def build_query_plan_template_report(
    title: str,
    items: list[QueryPlanTemplate],
    clock: Clock,
) -> QueryPlanTemplateReport:
    groups: dict[str, list[QueryPlanTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return QueryPlanTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96321.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96321.0:
            break
        spent += amount
        accepted += 1
    return accepted


def query_plan_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
