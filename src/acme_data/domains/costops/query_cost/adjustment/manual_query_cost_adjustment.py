"""Manual query cost adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualQueryCostAdjustmentStatus(StrEnum):
    """Where a manual query cost adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualQueryCostAdjustment:
    """A manual query cost adjustment as the query cost team keeps it."""

    code: str
    title: str
    cost: float
    null_ratio: float
    retries: int
    job_id: str
    revision: int
    ratio: float
    status: ManualQueryCostAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryCostAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualQueryCostAdjustmentStatus) -> bool:
        match self.status:
            case ManualQueryCostAdjustmentStatus.DRAFT:
                match next_:
                    case ManualQueryCostAdjustmentStatus.PENDING:
                        return True
                return False
            case ManualQueryCostAdjustmentStatus.PENDING:
                match next_:
                    case ManualQueryCostAdjustmentStatus.ACTIVE | ManualQueryCostAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case ManualQueryCostAdjustmentStatus.ACTIVE:
                match next_:
                    case ManualQueryCostAdjustmentStatus.CLOSED:
                        return True
                return False
            case ManualQueryCostAdjustmentStatus.SUSPENDED:
                return next_ == ManualQueryCostAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: ManualQueryCostAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query cost adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.cost * self.null_ratio, 2)

    def copy(self) -> ManualQueryCostAdjustment:
        return ManualQueryCostAdjustment(
            code=self.code,
            title=self.title,
            cost=self.cost,
            null_ratio=self.null_ratio,
            retries=self.retries,
            job_id=self.job_id,
            revision=self.revision,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_query_cost_adjustment(code: str, title: str) -> ManualQueryCostAdjustment:
    """Starts a manual query cost adjustment in status draft."""
    return ManualQueryCostAdjustment(
        code=code,
        title=title,
        cost=0.0,
        null_ratio=0.0,
        retries=0,
        job_id="",
        revision=0,
        ratio=0.0,
        status=ManualQueryCostAdjustmentStatus.DRAFT,
    )


class ManualQueryCostAdjustmentRule(Protocol):
    """A rule a manual query cost adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryCostAdjustment) -> list[str]: ...


@dataclass
class ManualQueryCostAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ManualQueryCostAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualQueryCostAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostAdjustmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualQueryCostAdjustment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualQueryCostAdjustmentRequiredJobIdRule:
    message: str

    def check(self, item: ManualQueryCostAdjustment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualQueryCostAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ManualQueryCostAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: ManualQueryCostAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostAdjustmentValidator:
    """Runs every rule of a manual query cost adjustment."""

    rules: list[ManualQueryCostAdjustmentRule]

    def validate(self, item: ManualQueryCostAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualQueryCostAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryCostAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_cost_adjustment_validator() -> ManualQueryCostAdjustmentValidator:
    return ManualQueryCostAdjustmentValidator(
        rules=[ManualQueryCostAdjustmentCodePrefixRule(prefix="Q"), ManualQueryCostAdjustmentCodeLengthRule(max_length=255), ManualQueryCostAdjustmentNullRatioRangeRule(min=3.1, max=762.8), ManualQueryCostAdjustmentRequiredJobIdRule(message="manual query cost adjustment needs a value"), ManualQueryCostAdjustmentAllowedCodeRule(allowed=["legacy", "default"]), ManualQueryCostAdjustmentRequiredTitleRule(message="manual query cost adjustment needs this field")],
    )


class ManualQueryCostAdjustmentStore(Protocol):
    """Keeps manual query cost adjustments by code."""

    def find(self, code: str) -> ManualQueryCostAdjustment | None: ...

    def save(self, item: ManualQueryCostAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryCostAdjustment]: ...


@dataclass
class MemoryManualQueryCostAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryCostAdjustment]
    order: list[str]

    def find(self, code: str) -> ManualQueryCostAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryCostAdjustment) -> None:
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

    def list(self) -> list[ManualQueryCostAdjustment]:
        out: list[ManualQueryCostAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_cost_adjustment_store() -> ManualQueryCostAdjustmentStore:
    return MemoryManualQueryCostAdjustmentStore(items={}, order=[])


@dataclass
class CachedManualQueryCostAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryCostAdjustmentStore
    entries: dict[str, ManualQueryCostAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryCostAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryCostAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryCostAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryCostAdjustment]:
        return self.inner.list()


def new_cached_manual_query_cost_adjustment_store(
    inner: MemoryManualQueryCostAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryCostAdjustmentStore:
    return CachedManualQueryCostAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryCostAdjustmentQuery:
    """Selects manual query cost adjustments. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryCostAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryCostAdjustment]) -> list[ManualQueryCostAdjustment]:
        matched: list[ManualQueryCostAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_cost_adjustments(
    store: ManualQueryCostAdjustmentStore,
    query: ManualQueryCostAdjustmentQuery,
) -> list[ManualQueryCostAdjustment]:
    return query.apply(store.list())


class ManualQueryCostAdjustmentAdjuster(Protocol):
    """One step of the manual query cost adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float: ...


@dataclass
class CapManualQueryCostAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualQueryCostAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleManualQueryCostAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualQueryCostAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualQueryCostAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualQueryCostAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualQueryCostAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualQueryCostAdjustmentEngine:
    """Runs the manual query cost adjustment steps in order and keeps a trace of each."""

    steps: list[ManualQueryCostAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualQueryCostAdjustment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQueryCostAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_query_cost_adjustment_engine() -> ManualQueryCostAdjustmentEngine:
    return ManualQueryCostAdjustmentEngine(
        steps=[CapManualQueryCostAdjustmentAdjuster(cap=26977.0), MinimumManualQueryCostAdjustmentAdjuster(minimum=39.3), TitleManualQueryCostAdjustmentAdjuster(factors={"retail": 0.98}), PercentManualQueryCostAdjustmentAdjuster(percent=-7.2), RoundingManualQueryCostAdjustmentAdjuster(step=0.25), TieredManualQueryCostAdjustmentAdjuster(bounds=[4877.0, 7038.0, 7578.0], rates=[1.01, 0.94, 0.93])],
        trace=[],
        floor=3.6,
        ceiling=95173.8,
    )


@dataclass
class ManualQueryCostAdjustmentView:
    """How screens and exports show a manual query cost adjustment."""

    code: str
    title_text: str
    cost: str
    null_ratio_text: str
    retries: str
    job_id_text: str
    revision_text: str
    ratio_text: str
    status_label: str


def to_manual_query_cost_adjustment_view(item: ManualQueryCostAdjustment) -> ManualQueryCostAdjustmentView:
    return ManualQueryCostAdjustmentView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 40),
        cost=format(item.cost, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        retries=str(item.retries),
        job_id_text=item.job_id,
        revision_text=str(item.revision),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_query_cost_adjustment_views(
    items: list[ManualQueryCostAdjustment],
) -> list[ManualQueryCostAdjustmentView]:
    views: list[ManualQueryCostAdjustmentView] = []
    for item in items:
        views.append(to_manual_query_cost_adjustment_view(item))
    return views


def sum_manual_query_cost_adjustment_view(view: ManualQueryCostAdjustmentView) -> float:
    parsed_cost = float(view.cost)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_retries = int(view.retries)
    return parsed_cost + parsed_null_ratio + float(parsed_retries)


@dataclass
class ManualQueryCostAdjustmentReport:
    """Totals of manual query cost adjustments by title."""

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


def build_manual_query_cost_adjustment_report(
    title: str,
    items: list[ManualQueryCostAdjustment],
    clock: Clock,
) -> ManualQueryCostAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualQueryCostAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualQueryCostAdjustmentCoordinator:
    """Moves manual query cost adjustments through their life cycle and keeps a journal of what it did."""

    store: ManualQueryCostAdjustmentStore
    validator: ManualQueryCostAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: ManualQueryCostAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQueryCostAdjustmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQueryCostAdjustmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost adjustment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_manual_query_cost_adjustment_coordinator(
    store: ManualQueryCostAdjustmentStore,
    clock: Clock,
) -> ManualQueryCostAdjustmentCoordinator:
    return ManualQueryCostAdjustmentCoordinator(
        store=store,
        validator=default_manual_query_cost_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_query_cost_adjustment_engine(),
    )


def manual_query_cost_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def manual_query_cost_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_query_cost_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9658.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9658.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_query_cost_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
