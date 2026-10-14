"""Budget adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.claim.legacy_query_cost_claim import LegacyQueryCostClaim
from acme_data.domains.costops.query_cost.claim.manual_query_cost_target import manual_query_cost_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetAdjustmentStatus(StrEnum):
    """Where a budget adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BudgetAdjustment:
    """A budget adjustment as the budget team keeps it."""

    code: str
    name: str
    retries: int
    watermark: int
    model_id: str
    margin: float
    discount: float
    status: BudgetAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BudgetAdjustmentStatus) -> bool:
        match self.status:
            case BudgetAdjustmentStatus.PLANNED:
                match next_:
                    case BudgetAdjustmentStatus.IN_PROGRESS:
                        return True
                return False
            case BudgetAdjustmentStatus.SCHEDULED:
                match next_:
                    case BudgetAdjustmentStatus.IN_PROGRESS | BudgetAdjustmentStatus.COMPLETED:
                        return True
                return False
            case BudgetAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case BudgetAdjustmentStatus.COMPLETED | BudgetAdjustmentStatus.CANCELLED:
                        return True
                return False
            case BudgetAdjustmentStatus.COMPLETED:
                match next_:
                    case BudgetAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'budget adjustment'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.retries) * self.margin, 2)

    def copy(self) -> BudgetAdjustment:
        return BudgetAdjustment(
            code=self.code,
            name=self.name,
            retries=self.retries,
            watermark=self.watermark,
            model_id=self.model_id,
            margin=self.margin,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_adjustment(code: str, name: str) -> BudgetAdjustment:
    """Starts a budget adjustment in status planned."""
    return BudgetAdjustment(
        code=code,
        name=name,
        retries=0,
        watermark=0,
        model_id="",
        margin=0.0,
        discount=0.0,
        status=BudgetAdjustmentStatus.PLANNED,
    )


class BudgetAdjustmentRule(Protocol):
    """A rule a budget adjustment must pass. Check returns its problems, or none."""

    def check(self, item: BudgetAdjustment) -> list[str]: ...


@dataclass
class BudgetAdjustmentRequiredNameRule:
    message: str

    def check(self, item: BudgetAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetAdjustmentMarginRangeRule:
    min: float
    max: float

    def check(self, item: BudgetAdjustment) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: BudgetAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetAdjustmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BudgetAdjustment) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetAdjustmentValidator:
    """Runs every rule of a budget adjustment."""

    rules: list[BudgetAdjustmentRule]

    def validate(self, item: BudgetAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_adjustment_validator() -> BudgetAdjustmentValidator:
    return BudgetAdjustmentValidator(
        rules=[BudgetAdjustmentRequiredNameRule(message="budget adjustment needs a value"), BudgetAdjustmentMarginRangeRule(min=8.5, max=1234.7), BudgetAdjustmentNameLengthRule(max_length=64), BudgetAdjustmentRetriesRangeRule(min=32, max=80)],
    )


class BudgetAdjustmentStore(Protocol):
    """Keeps budget adjustments by code."""

    def find(self, code: str) -> BudgetAdjustment | None: ...

    def save(self, item: BudgetAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetAdjustment]: ...


@dataclass
class MemoryBudgetAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetAdjustment]
    order: list[str]

    def find(self, code: str) -> BudgetAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetAdjustment) -> None:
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

    def list(self) -> list[BudgetAdjustment]:
        out: list[BudgetAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_adjustment_store() -> BudgetAdjustmentStore:
    return MemoryBudgetAdjustmentStore(items={}, order=[])


@dataclass
class CachedBudgetAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetAdjustmentStore
    entries: dict[str, BudgetAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetAdjustment]:
        return self.inner.list()


def new_cached_budget_adjustment_store(
    inner: MemoryBudgetAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> BudgetAdjustmentStore:
    return CachedBudgetAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetAdjustmentQuery:
    """Selects budget adjustments. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetAdjustment]) -> list[BudgetAdjustment]:
        matched: list[BudgetAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_adjustments(store: BudgetAdjustmentStore, query: BudgetAdjustmentQuery) -> list[BudgetAdjustment]:
    return query.apply(store.list())


class BudgetAdjustmentModifier(Protocol):
    """One step of the budget adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetAdjustment, value: float) -> float: ...


@dataclass
class MinimumBudgetAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBudgetAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BudgetAdjustmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: BudgetAdjustment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedBudgetAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBudgetAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBudgetAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BudgetAdjustmentEngine:
    """Runs the budget adjustment steps in order and keeps a trace of each."""

    steps: list[BudgetAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BudgetAdjustment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_budget_adjustment_engine(flags: Registry) -> BudgetAdjustmentEngine:
    return BudgetAdjustmentEngine(
        steps=[MinimumBudgetAdjustmentAdjuster(minimum=3.3), TieredBudgetAdjustmentAdjuster(bounds=[1555.0, 2221.0, 4559.0, 6684.0], rates=[1.06, 0.95, 0.96, 1.03]), BudgetAdjustmentRetriesOffsetAdjuster(weight=0.06), FlaggedBudgetAdjustmentAdjuster(flags=flags, flag="budget-adjustment-seasonal", percent=-7.2), PercentBudgetAdjustmentAdjuster(percent=-22.9), CapBudgetAdjustmentAdjuster(cap=40205.0)],
        trace=[],
        floor=1.1,
        ceiling=1509.9,
    )


@dataclass
class BudgetAdjustmentView:
    """How screens and exports show a budget adjustment."""

    code: str
    name: str
    retries: str
    watermark: str
    model_id: str
    margin: str
    discount: str
    status_label: str


def to_budget_adjustment_view(item: BudgetAdjustment) -> BudgetAdjustmentView:
    return BudgetAdjustmentView(
        code=item.code,
        name=item.name,
        retries=str(item.retries),
        watermark=str(item.watermark),
        model_id=item.model_id,
        margin=format(item.margin, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_adjustment_views(items: list[BudgetAdjustment]) -> list[BudgetAdjustmentView]:
    views: list[BudgetAdjustmentView] = []
    for item in items:
        views.append(to_budget_adjustment_view(item))
    return views


def sum_budget_adjustment_view(view: BudgetAdjustmentView) -> float:
    parsed_retries = int(view.retries)
    parsed_watermark = int(view.watermark)
    parsed_margin = float(view.margin)
    return float(parsed_retries) + float(parsed_watermark) + parsed_margin


@dataclass
class BudgetAdjustmentReport:
    """Totals of budget adjustments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_budget_adjustment_report(
    title: str,
    items: list[BudgetAdjustment],
    clock: Clock,
) -> BudgetAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return BudgetAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetAdjustmentService:
    """Moves budget adjustments through their life cycle and keeps a journal of what it did."""

    store: BudgetAdjustmentStore
    validator: BudgetAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: BudgetAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget adjustment {code} not found")
        result = self.engine.compute(item)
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


def new_budget_adjustment_service(
    store: BudgetAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> BudgetAdjustmentService:
    return BudgetAdjustmentService(
        store=store,
        validator=default_budget_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_budget_adjustment_engine(flags),
    )


def probe_budget_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_budget_adjustment_code(code: str) -> str:
    """Puts a budget adjustment code in its canonical BA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BA-"):
        return clean
    return f"BA-{clean.replace(' ', '-')}"


def summarize_legacy_query_cost_claims_for_adjustment(items: list[LegacyQueryCostClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_budget_adjustments_from_claim(items: list[LegacyQueryCostClaim]) -> list[BudgetAdjustment]:
    out: list[BudgetAdjustment] = []
    for item in items:
        derived = new_budget_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_budget_adjustment(item: BudgetAdjustment) -> str:
    return manual_query_cost_target_bucket(item.net_total())
