"""Dimension exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class DimensionExceptionStatus(StrEnum):
    """Where a dimension exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DimensionException:
    """The record of a dimension exception and its current status."""

    code: str
    name: str
    ceiling: float
    channel: str
    batch_size: int
    column: str
    status: DimensionExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionExceptionStatus) -> bool:
        match self.status:
            case DimensionExceptionStatus.CREATED:
                match next_:
                    case DimensionExceptionStatus.VALIDATED:
                        return True
                return False
            case DimensionExceptionStatus.VALIDATED:
                return next_ == DimensionExceptionStatus.RETIRED
            case DimensionExceptionStatus.PUBLISHED:
                return next_ == DimensionExceptionStatus.RETIRED
        return False

    def move_to(self, next_: DimensionExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.batch_size) * self.ceiling, 2)

    def copy(self) -> DimensionException:
        return DimensionException(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            channel=self.channel,
            batch_size=self.batch_size,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dimension_exception(code: str, name: str) -> DimensionException:
    """Starts a dimension exception in status created."""
    return DimensionException(
        code=code,
        name=name,
        ceiling=0.0,
        channel="",
        batch_size=0,
        column="",
        status=DimensionExceptionStatus.CREATED,
    )


class DimensionExceptionRule(Protocol):
    """A rule a dimension exception must pass. Check returns its problems, or none."""

    def check(self, item: DimensionException) -> list[str]: ...


@dataclass
class DimensionExceptionCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DimensionException) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class DimensionExceptionCodePrefixRule:
    prefix: str

    def check(self, item: DimensionException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionExceptionCodeLengthRule:
    max_length: int

    def check(self, item: DimensionException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionExceptionColumnLengthRule:
    max_length: int

    def check(self, item: DimensionException) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionExceptionRequiredCodeRule:
    message: str

    def check(self, item: DimensionException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionExceptionValidator:
    """Runs every rule of a dimension exception."""

    rules: list[DimensionExceptionRule]

    def validate(self, item: DimensionException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_exception_validator() -> DimensionExceptionValidator:
    return DimensionExceptionValidator(
        rules=[DimensionExceptionCeilingRangeRule(min=2.6, max=1911.8), DimensionExceptionCodePrefixRule(prefix="REF"), DimensionExceptionCodeLengthRule(max_length=32), DimensionExceptionColumnLengthRule(max_length=64), DimensionExceptionRequiredCodeRule(message="dimension exception needs this field")],
    )


class DimensionExceptionStore(Protocol):
    """Keeps dimension exceptions by code."""

    def find(self, code: str) -> DimensionException | None: ...

    def save(self, item: DimensionException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionException]: ...


@dataclass
class MemoryDimensionExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionException]
    order: list[str]

    def find(self, code: str) -> DimensionException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionException) -> None:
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

    def list(self) -> list[DimensionException]:
        out: list[DimensionException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_exception_store() -> DimensionExceptionStore:
    return MemoryDimensionExceptionStore(items={}, order=[])


@dataclass
class CachedDimensionExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionExceptionStore
    entries: dict[str, DimensionException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionException]:
        return self.inner.list()


def new_cached_dimension_exception_store(
    inner: MemoryDimensionExceptionStore,
    ttl: int,
    clock: Clock,
) -> DimensionExceptionStore:
    return CachedDimensionExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionExceptionQuery:
    """Selects dimension exceptions. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionException) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionException]) -> list[DimensionException]:
        matched: list[DimensionException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_exceptions(
    store: DimensionExceptionStore,
    query: DimensionExceptionQuery,
) -> list[DimensionException]:
    return query.apply(store.list())


class DimensionExceptionFactor(Protocol):
    """One step of the dimension exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionException, value: float) -> float: ...


@dataclass
class TieredDimensionExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelDimensionExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DimensionException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionExceptionCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: DimensionException, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedDimensionExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDimensionExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionExceptionEngine:
    """Runs the dimension exception steps in order and keeps a trace of each."""

    steps: list[DimensionExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DimensionException) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dimension_exception_engine(flags: Registry) -> DimensionExceptionEngine:
    return DimensionExceptionEngine(
        steps=[TieredDimensionExceptionAdjuster(bounds=[85.0, 1882.0, 8282.0, 9951.0], rates=[0.88, 0.97, 1.14, 1.12]), ChannelDimensionExceptionAdjuster(factors={"central": 1.29}), DimensionExceptionCeilingOffsetAdjuster(weight=1.39), FlaggedDimensionExceptionAdjuster(flags=flags, flag="dimension-exception-manual", percent=-4.2), CapDimensionExceptionAdjuster(cap=2612.0), PercentDimensionExceptionAdjuster(percent=12.7)],
        trace=[],
        floor=1.7,
        ceiling=44608.5,
    )


@dataclass
class DimensionExceptionWorkflow:
    """Moves dimension exceptions through their life cycle and keeps a journal of what it did."""

    store: DimensionExceptionStore
    validator: DimensionExceptionValidator
    clock: Clock
    journal: list[str]
    engine: DimensionExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension exception {code} not found")
        result = self.engine.price(item)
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


def new_dimension_exception_workflow(
    store: DimensionExceptionStore,
    clock: Clock,
    flags: Registry,
) -> DimensionExceptionWorkflow:
    return DimensionExceptionWorkflow(
        store=store,
        validator=default_dimension_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_exception_engine(flags),
    )


def dimension_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80094.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80094.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dimension_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
