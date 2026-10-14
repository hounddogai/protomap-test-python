"""Regional measure entries: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalMeasureEntryStatus(StrEnum):
    """Where a regional measure entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalMeasureEntry:
    """One regional measure entry, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    active: bool
    margin: float
    weight: float
    rate: float
    country: str
    status: RegionalMeasureEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMeasureEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalMeasureEntryStatus) -> bool:
        match self.status:
            case RegionalMeasureEntryStatus.DRAFT:
                match next_:
                    case RegionalMeasureEntryStatus.ACTIVE | RegionalMeasureEntryStatus.SUSPENDED:
                        return True
                return False
            case RegionalMeasureEntryStatus.PENDING:
                match next_:
                    case RegionalMeasureEntryStatus.ACTIVE | RegionalMeasureEntryStatus.SUSPENDED:
                        return True
                return False
            case RegionalMeasureEntryStatus.ACTIVE:
                match next_:
                    case RegionalMeasureEntryStatus.SUSPENDED:
                        return True
                return False
            case RegionalMeasureEntryStatus.SUSPENDED:
                match next_:
                    case RegionalMeasureEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalMeasureEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional measure entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional measure entry'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.null_ratio + self.margin, 2)

    def copy(self) -> RegionalMeasureEntry:
        return RegionalMeasureEntry(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            active=self.active,
            margin=self.margin,
            weight=self.weight,
            rate=self.rate,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_measure_entry(code: str, name: str) -> RegionalMeasureEntry:
    """Starts a regional measure entry in status draft."""
    return RegionalMeasureEntry(
        code=code,
        name=name,
        null_ratio=0.0,
        active=False,
        margin=0.0,
        weight=0.0,
        rate=0.0,
        country="",
        status=RegionalMeasureEntryStatus.DRAFT,
    )


class RegionalMeasureEntryRule(Protocol):
    """A rule a regional measure entry must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMeasureEntry) -> list[str]: ...


@dataclass
class RegionalMeasureEntryRequiredCountryRule:
    message: str

    def check(self, item: RegionalMeasureEntry) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureEntryNameLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureEntryCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureEntryCountryLengthRule:
    max_length: int

    def check(self, item: RegionalMeasureEntry) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMeasureEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMeasureEntry) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMeasureEntryRequiredCodeRule:
    message: str

    def check(self, item: RegionalMeasureEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMeasureEntryValidator:
    """Runs every rule of a regional measure entry."""

    rules: list[RegionalMeasureEntryRule]

    def validate(self, item: RegionalMeasureEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMeasureEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMeasureEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_measure_entry_validator() -> RegionalMeasureEntryValidator:
    return RegionalMeasureEntryValidator(
        rules=[RegionalMeasureEntryRequiredCountryRule(message="regional measure entry needs a value"), RegionalMeasureEntryNameLengthRule(max_length=80), RegionalMeasureEntryCodeLengthRule(max_length=3600), RegionalMeasureEntryCountryLengthRule(max_length=1000), RegionalMeasureEntryRateRangeRule(min=5.5, max=4154.7), RegionalMeasureEntryRequiredCodeRule(message="regional measure entry needs this field")],
    )


class RegionalMeasureEntryStore(Protocol):
    """Keeps regional measure entries by code."""

    def find(self, code: str) -> RegionalMeasureEntry | None: ...

    def save(self, item: RegionalMeasureEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMeasureEntry]: ...


@dataclass
class MemoryRegionalMeasureEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMeasureEntry]
    order: list[str]

    def find(self, code: str) -> RegionalMeasureEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMeasureEntry) -> None:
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

    def list(self) -> list[RegionalMeasureEntry]:
        out: list[RegionalMeasureEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_measure_entry_store() -> RegionalMeasureEntryStore:
    return MemoryRegionalMeasureEntryStore(items={}, order=[])


@dataclass
class CachedRegionalMeasureEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMeasureEntryStore
    entries: dict[str, RegionalMeasureEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMeasureEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMeasureEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMeasureEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMeasureEntry]:
        return self.inner.list()


def new_cached_regional_measure_entry_store(
    inner: MemoryRegionalMeasureEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalMeasureEntryStore:
    return CachedRegionalMeasureEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMeasureEntryQuery:
    """Selects regional measure entries. Empty fields match all."""

    country: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMeasureEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMeasureEntry]) -> list[RegionalMeasureEntry]:
        matched: list[RegionalMeasureEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_measure_entries(
    store: RegionalMeasureEntryStore,
    query: RegionalMeasureEntryQuery,
) -> list[RegionalMeasureEntry]:
    return query.apply(store.list())


class RegionalMeasureEntryAdjuster(Protocol):
    """One step of the regional measure entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMeasureEntry, value: float) -> float: ...


@dataclass
class RegionalMeasureEntryRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: RegionalMeasureEntry, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RoundingRegionalMeasureEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMeasureEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRegionalMeasureEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMeasureEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalMeasureEntryEngine:
    """Runs the regional measure entry steps in order and keeps a trace of each."""

    steps: list[RegionalMeasureEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalMeasureEntry) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RegionalMeasureEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_measure_entry_engine() -> RegionalMeasureEntryEngine:
    return RegionalMeasureEntryEngine(
        steps=[RegionalMeasureEntryRateOffsetAdjuster(weight=0.64), RoundingRegionalMeasureEntryAdjuster(step=0.1), TieredRegionalMeasureEntryAdjuster(bounds=[176.0, 4730.0, 6944.0], rates=[1.18, 1.17, 0.82])],
        trace=[],
        floor=0.1,
        ceiling=3182.7,
    )


@dataclass
class RegionalMeasureEntryView:
    """How screens and exports show a regional measure entry."""

    code: str
    name: str
    null_ratio: str
    active: str
    margin_text: str
    weight: str
    rate: str
    country: str
    status_label: str


def to_regional_measure_entry_view(item: RegionalMeasureEntry) -> RegionalMeasureEntryView:
    return RegionalMeasureEntryView(
        code=truncate(item.code, 80),
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        margin_text=format(item.margin, ".2f"),
        weight=format(item.weight, ".2f"),
        rate=format(item.rate, ".2f"),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_regional_measure_entry_views(items: list[RegionalMeasureEntry]) -> list[RegionalMeasureEntryView]:
    views: list[RegionalMeasureEntryView] = []
    for item in items:
        views.append(to_regional_measure_entry_view(item))
    return views


def sum_regional_measure_entry_view(view: RegionalMeasureEntryView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_margin = float(view.margin_text)
    parsed_weight = float(view.weight)
    return parsed_null_ratio + parsed_margin + parsed_weight


@dataclass
class RegionalMeasureEntryReport:
    """Totals of regional measure entries by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_regional_measure_entry_report(
    title: str,
    items: list[RegionalMeasureEntry],
    clock: Clock,
) -> RegionalMeasureEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalMeasureEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalMeasureEntryWorkflow:
    """Moves regional measure entries through their life cycle and keeps a journal of what it did."""

    store: RegionalMeasureEntryStore
    validator: RegionalMeasureEntryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalMeasureEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMeasureEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMeasureEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional measure entry {code} not found")
        result = self.engine.evaluate(item)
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


def new_regional_measure_entry_workflow(
    store: RegionalMeasureEntryStore,
    clock: Clock,
) -> RegionalMeasureEntryWorkflow:
    return RegionalMeasureEntryWorkflow(
        store=store,
        validator=default_regional_measure_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_measure_entry_engine(),
    )


def classify_regional_measure_entry(score: float) -> str:
    """Names the band a regional measure entry score falls in."""
    if score < 19.6:
        return "low"
    if score < 55.6:
        return "high"
    return "minimal"


def regional_measure_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52728.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52728.0:
            break
        spent += amount
        accepted += 1
    return accepted
