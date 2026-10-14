"""Warehouse credit targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditTargetStatus(StrEnum):
    """Where a warehouse credit target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WarehouseCreditTarget:
    """The record of a warehouse credit target and its current status."""

    code: str
    title: str
    threshold: float
    amount: float
    attempts: int
    minimum: float
    sample_rate: float
    sequence: int
    ceiling: float
    window_days: int
    status: WarehouseCreditTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditTargetStatus) -> bool:
        match self.status:
            case WarehouseCreditTargetStatus.DRAFT:
                return next_ == WarehouseCreditTargetStatus.SUSPENDED
            case WarehouseCreditTargetStatus.PENDING:
                match next_:
                    case WarehouseCreditTargetStatus.SUSPENDED | WarehouseCreditTargetStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditTargetStatus.ACTIVE:
                match next_:
                    case WarehouseCreditTargetStatus.SUSPENDED | WarehouseCreditTargetStatus.CLOSED:
                        return True
                return False
            case WarehouseCreditTargetStatus.SUSPENDED:
                match next_:
                    case WarehouseCreditTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(float(self.window_days) + self.threshold, 2)

    def copy(self) -> WarehouseCreditTarget:
        return WarehouseCreditTarget(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            amount=self.amount,
            attempts=self.attempts,
            minimum=self.minimum,
            sample_rate=self.sample_rate,
            sequence=self.sequence,
            ceiling=self.ceiling,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_target(code: str, title: str) -> WarehouseCreditTarget:
    """Starts a warehouse credit target in status draft."""
    return WarehouseCreditTarget(
        code=code,
        title=title,
        threshold=0.0,
        amount=0.0,
        attempts=0,
        minimum=0.0,
        sample_rate=0.0,
        sequence=0,
        ceiling=0.0,
        window_days=0,
        status=WarehouseCreditTargetStatus.DRAFT,
    )


class WarehouseCreditTargetRule(Protocol):
    """A rule a warehouse credit target must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditTarget) -> list[str]: ...


@dataclass
class WarehouseCreditTargetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditTarget) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WarehouseCreditTargetTitleLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditTargetAmountRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditTarget) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditTargetValidator:
    """Runs every rule of a warehouse credit target."""

    rules: list[WarehouseCreditTargetRule]

    def validate(self, item: WarehouseCreditTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_target_validator() -> WarehouseCreditTargetValidator:
    return WarehouseCreditTargetValidator(
        rules=[WarehouseCreditTargetAttemptsRangeRule(min=64, max=255), WarehouseCreditTargetTitleLengthRule(max_length=86400), WarehouseCreditTargetAmountRangeRule(min=6.3, max=120.1)],
    )


class WarehouseCreditTargetStore(Protocol):
    """Keeps warehouse credit targets by code."""

    def find(self, code: str) -> WarehouseCreditTarget | None: ...

    def save(self, item: WarehouseCreditTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditTarget]: ...


@dataclass
class MemoryWarehouseCreditTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditTarget]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditTarget) -> None:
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

    def list(self) -> list[WarehouseCreditTarget]:
        out: list[WarehouseCreditTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_target_store() -> WarehouseCreditTargetStore:
    return MemoryWarehouseCreditTargetStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditTargetStore
    entries: dict[str, WarehouseCreditTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditTarget]:
        return self.inner.list()


def new_cached_warehouse_credit_target_store(
    inner: MemoryWarehouseCreditTargetStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditTargetStore:
    return CachedWarehouseCreditTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditTargetQuery:
    """Selects warehouse credit targets. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditTarget]) -> list[WarehouseCreditTarget]:
        matched: list[WarehouseCreditTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_targets(
    store: WarehouseCreditTargetStore,
    query: WarehouseCreditTargetQuery,
) -> list[WarehouseCreditTarget]:
    return query.apply(store.list())


class WarehouseCreditTargetFactor(Protocol):
    """One step of the warehouse credit target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditTarget, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWarehouseCreditTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWarehouseCreditTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WarehouseCreditTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWarehouseCreditTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWarehouseCreditTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditTargetEngine:
    """Runs the warehouse credit target steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditTarget) -> float:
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

    def evaluate_all(self, items: list[WarehouseCreditTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_target_engine(flags: Registry) -> WarehouseCreditTargetEngine:
    return WarehouseCreditTargetEngine(
        steps=[MinimumWarehouseCreditTargetAdjuster(minimum=6.4), RoundingWarehouseCreditTargetAdjuster(step=0.1), TitleWarehouseCreditTargetAdjuster(factors={"north": 1.31}), CapWarehouseCreditTargetAdjuster(cap=42964.0), FlaggedWarehouseCreditTargetAdjuster(flags=flags, flag="warehouse-credit-target-legacy", percent=-9.8)],
        trace=[],
        floor=2.6,
        ceiling=84766.0,
    )


@dataclass
class WarehouseCreditTargetView:
    """How screens and exports show a warehouse credit target."""

    code: str
    title_text: str
    threshold_text: str
    amount: str
    attempts: str
    minimum_text: str
    sample_rate: str
    sequence: str
    ceiling: str
    window_days: str
    status_label: str


def to_warehouse_credit_target_view(item: WarehouseCreditTarget) -> WarehouseCreditTargetView:
    return WarehouseCreditTargetView(
        code=item.code,
        title_text=truncate(item.title, 120),
        threshold_text=format(item.threshold, ".2f"),
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        minimum_text=format(item.minimum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        sequence=str(item.sequence),
        ceiling=format(item.ceiling, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_target_views(items: list[WarehouseCreditTarget]) -> list[WarehouseCreditTargetView]:
    views: list[WarehouseCreditTargetView] = []
    for item in items:
        views.append(to_warehouse_credit_target_view(item))
    return views


def sum_warehouse_credit_target_view(view: WarehouseCreditTargetView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    return parsed_threshold + parsed_amount + float(parsed_attempts)


@dataclass
class WarehouseCreditTargetReport:
    """Totals of warehouse credit targets by title."""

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


def build_warehouse_credit_target_report(
    title: str,
    items: list[WarehouseCreditTarget],
    clock: Clock,
) -> WarehouseCreditTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditTargetWorkflow:
    """Moves warehouse credit targets through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditTargetStore
    validator: WarehouseCreditTargetValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit target {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_warehouse_credit_target_workflow(
    store: WarehouseCreditTargetStore,
    clock: Clock,
    flags: Registry,
) -> WarehouseCreditTargetWorkflow:
    return WarehouseCreditTargetWorkflow(
        store=store,
        validator=default_warehouse_credit_target_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_target_engine(flags),
    )


def warehouse_credit_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_warehouse_credit_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def warehouse_credit_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28788.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28788.0:
            break
        spent += amount
        accepted += 1
    return accepted


def warehouse_credit_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
