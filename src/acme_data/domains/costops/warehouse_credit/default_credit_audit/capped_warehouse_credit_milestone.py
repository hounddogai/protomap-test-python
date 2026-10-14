"""Capped warehouse credit milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedWarehouseCreditMilestoneStatus(StrEnum):
    """Where a capped warehouse credit milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedWarehouseCreditMilestone:
    """A capped warehouse credit milestone as the warehouse credit team keeps it."""

    code: str
    name: str
    attempts: int
    cost: float
    retries: int
    version: int
    ceiling: float
    priority: int
    status: CappedWarehouseCreditMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedWarehouseCreditMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedWarehouseCreditMilestoneStatus) -> bool:
        match self.status:
            case CappedWarehouseCreditMilestoneStatus.PLANNED:
                match next_:
                    case CappedWarehouseCreditMilestoneStatus.COMPLETED:
                        return True
                return False
            case CappedWarehouseCreditMilestoneStatus.SCHEDULED:
                return next_ == CappedWarehouseCreditMilestoneStatus.CANCELLED
            case CappedWarehouseCreditMilestoneStatus.IN_PROGRESS:
                return next_ == CappedWarehouseCreditMilestoneStatus.COMPLETED or next_ == CappedWarehouseCreditMilestoneStatus.CANCELLED
            case CappedWarehouseCreditMilestoneStatus.COMPLETED:
                return next_ == CappedWarehouseCreditMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: CappedWarehouseCreditMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped warehouse credit milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.attempts) - float(self.priority), 2)

    def copy(self) -> CappedWarehouseCreditMilestone:
        return CappedWarehouseCreditMilestone(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            cost=self.cost,
            retries=self.retries,
            version=self.version,
            ceiling=self.ceiling,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_warehouse_credit_milestone(code: str, name: str) -> CappedWarehouseCreditMilestone:
    """Starts a capped warehouse credit milestone in status planned."""
    return CappedWarehouseCreditMilestone(
        code=code,
        name=name,
        attempts=0,
        cost=0.0,
        retries=0,
        version=0,
        ceiling=0.0,
        priority=0,
        status=CappedWarehouseCreditMilestoneStatus.PLANNED,
    )


class CappedWarehouseCreditMilestoneRule(Protocol):
    """A rule a capped warehouse credit milestone must pass. Check returns its problems, or none."""

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]: ...


@dataclass
class CappedWarehouseCreditMilestoneNameLengthRule:
    max_length: int

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedWarehouseCreditMilestoneVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CappedWarehouseCreditMilestoneRequiredNameRule:
    message: str

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedWarehouseCreditMilestoneAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class CappedWarehouseCreditMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedWarehouseCreditMilestoneRequiredCodeRule:
    message: str

    def check(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedWarehouseCreditMilestoneValidator:
    """Runs every rule of a capped warehouse credit milestone."""

    rules: list[CappedWarehouseCreditMilestoneRule]

    def validate(self, item: CappedWarehouseCreditMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedWarehouseCreditMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedWarehouseCreditMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_warehouse_credit_milestone_validator() -> CappedWarehouseCreditMilestoneValidator:
    return CappedWarehouseCreditMilestoneValidator(
        rules=[CappedWarehouseCreditMilestoneNameLengthRule(max_length=3600), CappedWarehouseCreditMilestoneVersionRangeRule(min=120, max=255), CappedWarehouseCreditMilestoneRequiredNameRule(message="capped warehouse credit milestone needs a value"), CappedWarehouseCreditMilestoneAttemptsRangeRule(min=16, max=86400), CappedWarehouseCreditMilestoneCodePrefixRule(prefix="ACM"), CappedWarehouseCreditMilestoneRequiredCodeRule(message="capped warehouse credit milestone needs a value")],
    )


class CappedWarehouseCreditMilestoneStore(Protocol):
    """Keeps capped warehouse credit milestones by code."""

    def find(self, code: str) -> CappedWarehouseCreditMilestone | None: ...

    def save(self, item: CappedWarehouseCreditMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedWarehouseCreditMilestone]: ...


@dataclass
class MemoryCappedWarehouseCreditMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedWarehouseCreditMilestone]
    order: list[str]

    def find(self, code: str) -> CappedWarehouseCreditMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedWarehouseCreditMilestone) -> None:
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

    def list(self) -> list[CappedWarehouseCreditMilestone]:
        out: list[CappedWarehouseCreditMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_warehouse_credit_milestone_store() -> CappedWarehouseCreditMilestoneStore:
    return MemoryCappedWarehouseCreditMilestoneStore(items={}, order=[])


@dataclass
class CachedCappedWarehouseCreditMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedWarehouseCreditMilestoneStore
    entries: dict[str, CappedWarehouseCreditMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedWarehouseCreditMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedWarehouseCreditMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedWarehouseCreditMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedWarehouseCreditMilestone]:
        return self.inner.list()


def new_cached_capped_warehouse_credit_milestone_store(
    inner: MemoryCappedWarehouseCreditMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CappedWarehouseCreditMilestoneStore:
    return CachedCappedWarehouseCreditMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedWarehouseCreditMilestoneQuery:
    """Selects capped warehouse credit milestones. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedWarehouseCreditMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedWarehouseCreditMilestone]) -> list[CappedWarehouseCreditMilestone]:
        matched: list[CappedWarehouseCreditMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_warehouse_credit_milestones(
    store: CappedWarehouseCreditMilestoneStore,
    query: CappedWarehouseCreditMilestoneQuery,
) -> list[CappedWarehouseCreditMilestone]:
    return query.apply(store.list())


class CappedWarehouseCreditMilestoneFactor(Protocol):
    """One step of the capped warehouse credit milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float: ...


@dataclass
class TieredCappedWarehouseCreditMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameCappedWarehouseCreditMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedWarehouseCreditMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedWarehouseCreditMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedWarehouseCreditMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedWarehouseCreditMilestoneVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: CappedWarehouseCreditMilestone, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CappedWarehouseCreditMilestoneEngine:
    """Runs the capped warehouse credit milestone steps in order and keeps a trace of each."""

    steps: list[CappedWarehouseCreditMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedWarehouseCreditMilestone) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[CappedWarehouseCreditMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_warehouse_credit_milestone_engine() -> CappedWarehouseCreditMilestoneEngine:
    return CappedWarehouseCreditMilestoneEngine(
        steps=[TieredCappedWarehouseCreditMilestoneAdjuster(bounds=[614.0, 2849.0, 8114.0], rates=[1.2, 0.85, 0.91]), NameCappedWarehouseCreditMilestoneAdjuster(factors={"online": 0.83, "central": 0.71, "east": 1.32}), MinimumCappedWarehouseCreditMilestoneAdjuster(minimum=22.3), PercentCappedWarehouseCreditMilestoneAdjuster(percent=-18.3), RoundingCappedWarehouseCreditMilestoneAdjuster(step=0.05), CappedWarehouseCreditMilestoneVersionOffsetAdjuster(weight=1.78)],
        trace=[],
        floor=1.5,
        ceiling=34580.6,
    )


@dataclass
class CappedWarehouseCreditMilestoneView:
    """How screens and exports show a capped warehouse credit milestone."""

    code: str
    name: str
    attempts: str
    cost_text: str
    retries_text: str
    version: str
    ceiling_text: str
    priority_text: str
    status_label: str


def to_capped_warehouse_credit_milestone_view(
    item: CappedWarehouseCreditMilestone,
) -> CappedWarehouseCreditMilestoneView:
    return CappedWarehouseCreditMilestoneView(
        code=item.code,
        name=item.name,
        attempts=str(item.attempts),
        cost_text=format(item.cost, ".2f"),
        retries_text=str(item.retries),
        version=str(item.version),
        ceiling_text=format(item.ceiling, ".2f"),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_capped_warehouse_credit_milestone_views(
    items: list[CappedWarehouseCreditMilestone],
) -> list[CappedWarehouseCreditMilestoneView]:
    views: list[CappedWarehouseCreditMilestoneView] = []
    for item in items:
        views.append(to_capped_warehouse_credit_milestone_view(item))
    return views


def sum_capped_warehouse_credit_milestone_view(view: CappedWarehouseCreditMilestoneView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_cost = float(view.cost_text)
    parsed_retries = int(view.retries_text)
    return float(parsed_attempts) + parsed_cost + float(parsed_retries)


@dataclass
class CappedWarehouseCreditMilestoneReport:
    """Totals of capped warehouse credit milestones by name."""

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


def build_capped_warehouse_credit_milestone_report(
    title: str,
    items: list[CappedWarehouseCreditMilestone],
    clock: Clock,
) -> CappedWarehouseCreditMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedWarehouseCreditMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedWarehouseCreditMilestoneService:
    """Moves capped warehouse credit milestones through their life cycle and keeps a journal of what it did."""

    store: CappedWarehouseCreditMilestoneStore
    validator: CappedWarehouseCreditMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: CappedWarehouseCreditMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped warehouse credit milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedWarehouseCreditMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped warehouse credit milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedWarehouseCreditMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped warehouse credit milestone {code} not found")
        result = self.engine.price(item)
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


def new_capped_warehouse_credit_milestone_service(
    store: CappedWarehouseCreditMilestoneStore,
    clock: Clock,
) -> CappedWarehouseCreditMilestoneService:
    return CappedWarehouseCreditMilestoneService(
        store=store,
        validator=default_capped_warehouse_credit_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_warehouse_credit_milestone_engine(),
    )


def capped_warehouse_credit_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_warehouse_credit_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9345.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9345.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_warehouse_credit_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
