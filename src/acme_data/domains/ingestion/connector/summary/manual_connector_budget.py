"""Manual connector budgets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualConnectorBudgetStatus(StrEnum):
    """Where a manual connector budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualConnectorBudget:
    """A manual connector budget as the connector team keeps it."""

    code: str
    name: str
    quantity: int
    unit: str
    ratio: float
    row_count: int
    country: str
    maximum: float
    external_ref: str
    label: str
    status: ManualConnectorBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConnectorBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualConnectorBudgetStatus) -> bool:
        match self.status:
            case ManualConnectorBudgetStatus.IDLE:
                return next_ == ManualConnectorBudgetStatus.READY or next_ == ManualConnectorBudgetStatus.DRAINING
            case ManualConnectorBudgetStatus.WARMING:
                return next_ == ManualConnectorBudgetStatus.DRAINING or next_ == ManualConnectorBudgetStatus.STOPPED
            case ManualConnectorBudgetStatus.READY:
                match next_:
                    case ManualConnectorBudgetStatus.DRAINING | ManualConnectorBudgetStatus.STOPPED:
                        return True
                return False
            case ManualConnectorBudgetStatus.DRAINING:
                return next_ == ManualConnectorBudgetStatus.STOPPED
        return False

    def move_to(self, next_: ManualConnectorBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual connector budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.ratio + float(self.row_count), 2)

    def copy(self) -> ManualConnectorBudget:
        return ManualConnectorBudget(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            unit=self.unit,
            ratio=self.ratio,
            row_count=self.row_count,
            country=self.country,
            maximum=self.maximum,
            external_ref=self.external_ref,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_connector_budget(code: str, name: str) -> ManualConnectorBudget:
    """Starts a manual connector budget in status idle."""
    return ManualConnectorBudget(
        code=code,
        name=name,
        quantity=0,
        unit="",
        ratio=0.0,
        row_count=0,
        country="",
        maximum=0.0,
        external_ref="",
        label="",
        status=ManualConnectorBudgetStatus.IDLE,
    )


class ManualConnectorBudgetRule(Protocol):
    """A rule a manual connector budget must pass. Check returns its problems, or none."""

    def check(self, item: ManualConnectorBudget) -> list[str]: ...


@dataclass
class ManualConnectorBudgetCountryLengthRule:
    max_length: int

    def check(self, item: ManualConnectorBudget) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConnectorBudgetUnitLengthRule:
    max_length: int

    def check(self, item: ManualConnectorBudget) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConnectorBudgetRequiredCountryRule:
    message: str

    def check(self, item: ManualConnectorBudget) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorBudgetNameLengthRule:
    max_length: int

    def check(self, item: ManualConnectorBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConnectorBudgetRequiredUnitRule:
    message: str

    def check(self, item: ManualConnectorBudget) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorBudgetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ManualConnectorBudget) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConnectorBudgetValidator:
    """Runs every rule of a manual connector budget."""

    rules: list[ManualConnectorBudgetRule]

    def validate(self, item: ManualConnectorBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualConnectorBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConnectorBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_connector_budget_validator() -> ManualConnectorBudgetValidator:
    return ManualConnectorBudgetValidator(
        rules=[ManualConnectorBudgetCountryLengthRule(max_length=16), ManualConnectorBudgetUnitLengthRule(max_length=1000), ManualConnectorBudgetRequiredCountryRule(message="manual connector budget needs an entry"), ManualConnectorBudgetNameLengthRule(max_length=255), ManualConnectorBudgetRequiredUnitRule(message="manual connector budget needs this field"), ManualConnectorBudgetQuantityRangeRule(min=16, max=86400)],
    )


class ManualConnectorBudgetStore(Protocol):
    """Keeps manual connector budgets by code."""

    def find(self, code: str) -> ManualConnectorBudget | None: ...

    def save(self, item: ManualConnectorBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConnectorBudget]: ...


@dataclass
class MemoryManualConnectorBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConnectorBudget]
    order: list[str]

    def find(self, code: str) -> ManualConnectorBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConnectorBudget) -> None:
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

    def list(self) -> list[ManualConnectorBudget]:
        out: list[ManualConnectorBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_connector_budget_store() -> ManualConnectorBudgetStore:
    return MemoryManualConnectorBudgetStore(items={}, order=[])


@dataclass
class CachedManualConnectorBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConnectorBudgetStore
    entries: dict[str, ManualConnectorBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConnectorBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConnectorBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConnectorBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConnectorBudget]:
        return self.inner.list()


def new_cached_manual_connector_budget_store(
    inner: MemoryManualConnectorBudgetStore,
    ttl: int,
    clock: Clock,
) -> ManualConnectorBudgetStore:
    return CachedManualConnectorBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConnectorBudgetQuery:
    """Selects manual connector budgets. Empty fields match all."""

    unit: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConnectorBudget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConnectorBudget]) -> list[ManualConnectorBudget]:
        matched: list[ManualConnectorBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_connector_budgets(
    store: ManualConnectorBudgetStore,
    query: ManualConnectorBudgetQuery,
) -> list[ManualConnectorBudget]:
    return query.apply(store.list())


class ManualConnectorBudgetFactor(Protocol):
    """One step of the manual connector budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConnectorBudget, value: float) -> float: ...


@dataclass
class PercentManualConnectorBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualConnectorBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualConnectorBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualConnectorBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualConnectorBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualConnectorBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualConnectorBudgetEngine:
    """Runs the manual connector budget steps in order and keeps a trace of each."""

    steps: list[ManualConnectorBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualConnectorBudget) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualConnectorBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_connector_budget_engine() -> ManualConnectorBudgetEngine:
    return ManualConnectorBudgetEngine(
        steps=[PercentManualConnectorBudgetAdjuster(percent=8.6), CapManualConnectorBudgetAdjuster(cap=29587.0), TieredManualConnectorBudgetAdjuster(bounds=[392.0, 809.0, 5035.0], rates=[1.17, 0.82, 0.87])],
        trace=[],
        floor=1.7,
        ceiling=83295.3,
    )


@dataclass
class ManualConnectorBudgetView:
    """How screens and exports show a manual connector budget."""

    code: str
    name_text: str
    quantity: str
    unit_text: str
    ratio_text: str
    row_count: str
    country: str
    maximum: str
    external_ref: str
    label: str
    status_label: str


def to_manual_connector_budget_view(item: ManualConnectorBudget) -> ManualConnectorBudgetView:
    return ManualConnectorBudgetView(
        code=item.code,
        name_text=item.name,
        quantity=str(item.quantity),
        unit_text=item.unit,
        ratio_text=format(item.ratio, ".2f"),
        row_count=str(item.row_count),
        country=item.country,
        maximum=format(item.maximum, ".2f"),
        external_ref=item.external_ref,
        label=truncate(item.label, 120),
        status_label=f"{item.status}".upper(),
    )


def to_manual_connector_budget_views(items: list[ManualConnectorBudget]) -> list[ManualConnectorBudgetView]:
    views: list[ManualConnectorBudgetView] = []
    for item in items:
        views.append(to_manual_connector_budget_view(item))
    return views


def sum_manual_connector_budget_view(view: ManualConnectorBudgetView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ratio = float(view.ratio_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_quantity) + parsed_ratio + float(parsed_row_count)


@dataclass
class ManualConnectorBudgetReport:
    """Totals of manual connector budgets by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_manual_connector_budget_report(
    title: str,
    items: list[ManualConnectorBudget],
    clock: Clock,
) -> ManualConnectorBudgetReport:
    groups: dict[str, list[ManualConnectorBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConnectorBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ManualConnectorBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualConnectorBudgetService:
    """Moves manual connector budgets through their life cycle and keeps a journal of what it did."""

    store: ManualConnectorBudgetStore
    validator: ManualConnectorBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ManualConnectorBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConnectorBudgetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConnectorBudgetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual connector budget {code} not found")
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


def new_manual_connector_budget_service(
    store: ManualConnectorBudgetStore,
    clock: Clock,
) -> ManualConnectorBudgetService:
    return ManualConnectorBudgetService(
        store=store,
        validator=default_manual_connector_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_connector_budget_engine(),
    )


def manual_connector_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def manual_connector_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11017.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11017.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_connector_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
