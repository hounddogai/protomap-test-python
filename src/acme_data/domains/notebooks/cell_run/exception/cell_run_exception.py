"""Cell run exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CellRunExceptionStatus(StrEnum):
    """Where a cell run exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CellRunException:
    """The record of a cell run exception and its current status."""

    code: str
    name: str
    timezone: str
    partition: str
    version: int
    capacity: int
    owner_id: str
    cost: float
    status: CellRunExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunExceptionStatus) -> bool:
        match self.status:
            case CellRunExceptionStatus.CREATED:
                match next_:
                    case CellRunExceptionStatus.VALIDATED | CellRunExceptionStatus.PUBLISHED:
                        return True
                return False
            case CellRunExceptionStatus.VALIDATED:
                return next_ == CellRunExceptionStatus.PUBLISHED or next_ == CellRunExceptionStatus.RETIRED
            case CellRunExceptionStatus.PUBLISHED:
                return next_ == CellRunExceptionStatus.RETIRED
        return False

    def move_to(self, next_: CellRunExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.capacity) - self.cost, 2)

    def copy(self) -> CellRunException:
        return CellRunException(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            partition=self.partition,
            version=self.version,
            capacity=self.capacity,
            owner_id=self.owner_id,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_exception(code: str, name: str) -> CellRunException:
    """Starts a cell run exception in status created."""
    return CellRunException(
        code=code,
        name=name,
        timezone="",
        partition="",
        version=0,
        capacity=0,
        owner_id="",
        cost=0.0,
        status=CellRunExceptionStatus.CREATED,
    )


class CellRunExceptionRule(Protocol):
    """A rule a cell run exception must pass. Check returns its problems, or none."""

    def check(self, item: CellRunException) -> list[str]: ...


@dataclass
class CellRunExceptionRequiredTimezoneRule:
    message: str

    def check(self, item: CellRunException) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunExceptionTimezoneLengthRule:
    max_length: int

    def check(self, item: CellRunException) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunExceptionRequiredPartitionRule:
    message: str

    def check(self, item: CellRunException) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunExceptionCodeLengthRule:
    max_length: int

    def check(self, item: CellRunException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunExceptionCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CellRunException) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunExceptionValidator:
    """Runs every rule of a cell run exception."""

    rules: list[CellRunExceptionRule]

    def validate(self, item: CellRunException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_exception_validator() -> CellRunExceptionValidator:
    return CellRunExceptionValidator(
        rules=[CellRunExceptionRequiredTimezoneRule(message="cell run exception needs this field"), CellRunExceptionTimezoneLengthRule(max_length=86400), CellRunExceptionRequiredPartitionRule(message="cell run exception needs this field"), CellRunExceptionCodeLengthRule(max_length=1000), CellRunExceptionCapacityRangeRule(min=64, max=86400)],
    )


class CellRunExceptionStore(Protocol):
    """Keeps cell run exceptions by code."""

    def find(self, code: str) -> CellRunException | None: ...

    def save(self, item: CellRunException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunException]: ...


@dataclass
class MemoryCellRunExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunException]
    order: list[str]

    def find(self, code: str) -> CellRunException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunException) -> None:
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

    def list(self) -> list[CellRunException]:
        out: list[CellRunException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_exception_store() -> CellRunExceptionStore:
    return MemoryCellRunExceptionStore(items={}, order=[])


@dataclass
class CachedCellRunExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunExceptionStore
    entries: dict[str, CellRunException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunException]:
        return self.inner.list()


def new_cached_cell_run_exception_store(
    inner: MemoryCellRunExceptionStore,
    ttl: int,
    clock: Clock,
) -> CellRunExceptionStore:
    return CachedCellRunExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunExceptionQuery:
    """Selects cell run exceptions. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunException]) -> list[CellRunException]:
        matched: list[CellRunException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_exceptions(store: CellRunExceptionStore, query: CellRunExceptionQuery) -> list[CellRunException]:
    return query.apply(store.list())


class CellRunExceptionStep(Protocol):
    """One step of the cell run exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunException, value: float) -> float: ...


@dataclass
class PercentCellRunExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCellRunExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCellRunExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCellRunExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CellRunException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CellRunExceptionEngine:
    """Runs the cell run exception steps in order and keeps a trace of each."""

    steps: list[CellRunExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CellRunException) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[CellRunException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cell_run_exception_engine() -> CellRunExceptionEngine:
    return CellRunExceptionEngine(
        steps=[PercentCellRunExceptionAdjuster(percent=17.6), TieredCellRunExceptionAdjuster(bounds=[4152.0, 6833.0, 9592.0], rates=[0.83, 0.97, 0.97]), RoundingCellRunExceptionAdjuster(step=0.1), NameCellRunExceptionAdjuster(factors={"west": 1.13})],
        trace=[],
        floor=1.3,
        ceiling=98824.9,
    )


@dataclass
class CellRunExceptionView:
    """How screens and exports show a cell run exception."""

    code_text: str
    name_text: str
    timezone: str
    partition: str
    version: str
    capacity: str
    owner_id_text: str
    cost: str
    status_label: str


def to_cell_run_exception_view(item: CellRunException) -> CellRunExceptionView:
    return CellRunExceptionView(
        code_text=item.code,
        name_text=item.name,
        timezone=item.timezone,
        partition=item.partition,
        version=str(item.version),
        capacity=str(item.capacity),
        owner_id_text=item.owner_id,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_exception_views(items: list[CellRunException]) -> list[CellRunExceptionView]:
    views: list[CellRunExceptionView] = []
    for item in items:
        views.append(to_cell_run_exception_view(item))
    return views


def sum_cell_run_exception_view(view: CellRunExceptionView) -> float:
    parsed_version = int(view.version)
    parsed_capacity = int(view.capacity)
    parsed_cost = float(view.cost)
    return float(parsed_version) + float(parsed_capacity) + parsed_cost


@dataclass
class CellRunExceptionWorkflow:
    """Moves cell run exceptions through their life cycle and keeps a journal of what it did."""

    store: CellRunExceptionStore
    validator: CellRunExceptionValidator
    clock: Clock
    journal: list[str]
    engine: CellRunExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run exception {code} not found")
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


def new_cell_run_exception_workflow(store: CellRunExceptionStore, clock: Clock) -> CellRunExceptionWorkflow:
    return CellRunExceptionWorkflow(
        store=store,
        validator=default_cell_run_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_exception_engine(),
    )


def cell_run_exception_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_cell_run_exception_code(code: str) -> str:
    """Puts a cell run exception code in its canonical CRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRE-"):
        return clean
    return f"CRE-{clean.replace(' ', '-')}"


def cell_run_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
