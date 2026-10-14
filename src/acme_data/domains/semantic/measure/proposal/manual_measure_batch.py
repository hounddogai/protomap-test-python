"""Manual measure batches: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualMeasureBatchStatus(StrEnum):
    """Where a manual measure batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualMeasureBatch:
    """A manual measure batch as the measure team keeps it."""

    code: str
    label: str
    country: str
    description: str
    partition: str
    column: str
    amount: float
    status: ManualMeasureBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMeasureBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualMeasureBatchStatus) -> bool:
        match self.status:
            case ManualMeasureBatchStatus.IDLE:
                match next_:
                    case ManualMeasureBatchStatus.WARMING:
                        return True
                return False
            case ManualMeasureBatchStatus.WARMING:
                match next_:
                    case ManualMeasureBatchStatus.DRAINING | ManualMeasureBatchStatus.STOPPED:
                        return True
                return False
            case ManualMeasureBatchStatus.READY:
                match next_:
                    case ManualMeasureBatchStatus.DRAINING:
                        return True
                return False
            case ManualMeasureBatchStatus.DRAINING:
                match next_:
                    case ManualMeasureBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMeasureBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual measure batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ManualMeasureBatch:
        return ManualMeasureBatch(
            code=self.code,
            label=self.label,
            country=self.country,
            description=self.description,
            partition=self.partition,
            column=self.column,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_measure_batch(code: str, label: str) -> ManualMeasureBatch:
    """Starts a manual measure batch in status idle."""
    return ManualMeasureBatch(
        code=code,
        label=label,
        country="",
        description="",
        partition="",
        column="",
        amount=0.0,
        status=ManualMeasureBatchStatus.IDLE,
    )


class ManualMeasureBatchRule(Protocol):
    """A rule a manual measure batch must pass. Check returns its problems, or none."""

    def check(self, item: ManualMeasureBatch) -> list[str]: ...


@dataclass
class ManualMeasureBatchCountryLengthRule:
    max_length: int

    def check(self, item: ManualMeasureBatch) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureBatchDescriptionLengthRule:
    max_length: int

    def check(self, item: ManualMeasureBatch) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureBatchAmountRangeRule:
    min: float
    max: float

    def check(self, item: ManualMeasureBatch) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ManualMeasureBatchLabelLengthRule:
    max_length: int

    def check(self, item: ManualMeasureBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMeasureBatchValidator:
    """Runs every rule of a manual measure batch."""

    rules: list[ManualMeasureBatchRule]

    def validate(self, item: ManualMeasureBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualMeasureBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMeasureBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_measure_batch_validator() -> ManualMeasureBatchValidator:
    return ManualMeasureBatchValidator(
        rules=[ManualMeasureBatchCountryLengthRule(max_length=3600), ManualMeasureBatchDescriptionLengthRule(max_length=120), ManualMeasureBatchAmountRangeRule(min=0.6, max=4472.4), ManualMeasureBatchLabelLengthRule(max_length=32)],
    )


class ManualMeasureBatchStore(Protocol):
    """Keeps manual measure batches by code."""

    def find(self, code: str) -> ManualMeasureBatch | None: ...

    def save(self, item: ManualMeasureBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMeasureBatch]: ...


@dataclass
class MemoryManualMeasureBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMeasureBatch]
    order: list[str]

    def find(self, code: str) -> ManualMeasureBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMeasureBatch) -> None:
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

    def list(self) -> list[ManualMeasureBatch]:
        out: list[ManualMeasureBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_measure_batch_store() -> ManualMeasureBatchStore:
    return MemoryManualMeasureBatchStore(items={}, order=[])


@dataclass
class CachedManualMeasureBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMeasureBatchStore
    entries: dict[str, ManualMeasureBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMeasureBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMeasureBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMeasureBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMeasureBatch]:
        return self.inner.list()


def new_cached_manual_measure_batch_store(
    inner: MemoryManualMeasureBatchStore,
    ttl: int,
    clock: Clock,
) -> ManualMeasureBatchStore:
    return CachedManualMeasureBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMeasureBatchQuery:
    """Selects manual measure batches. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMeasureBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMeasureBatch]) -> list[ManualMeasureBatch]:
        matched: list[ManualMeasureBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_measure_batches(
    store: ManualMeasureBatchStore,
    query: ManualMeasureBatchQuery,
) -> list[ManualMeasureBatch]:
    return query.apply(store.list())


class ManualMeasureBatchFactor(Protocol):
    """One step of the manual measure batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMeasureBatch, value: float) -> float: ...


@dataclass
class RoundingManualMeasureBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualMeasureBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualMeasureBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualMeasureBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualMeasureBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualMeasureBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryManualMeasureBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ManualMeasureBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualMeasureBatchAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ManualMeasureBatch, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapManualMeasureBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualMeasureBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualMeasureBatchEngine:
    """Runs the manual measure batch steps in order and keeps a trace of each."""

    steps: list[ManualMeasureBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualMeasureBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualMeasureBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_measure_batch_engine(flags: Registry) -> ManualMeasureBatchEngine:
    return ManualMeasureBatchEngine(
        steps=[RoundingManualMeasureBatchAdjuster(step=0.5), MinimumManualMeasureBatchAdjuster(minimum=16.1), FlaggedManualMeasureBatchAdjuster(flags=flags, flag="manual-measure-batch-pending", percent=5.2), CountryManualMeasureBatchAdjuster(factors={"online": 1.02, "central": 0.76, "south": 0.87}), ManualMeasureBatchAmountOffsetAdjuster(weight=1.14), CapManualMeasureBatchAdjuster(cap=39641.0)],
        trace=[],
        floor=2.3,
        ceiling=72451.5,
    )


@dataclass
class ManualMeasureBatchReport:
    """Totals of manual measure batches by country."""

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


def build_manual_measure_batch_report(
    title: str,
    items: list[ManualMeasureBatch],
    clock: Clock,
) -> ManualMeasureBatchReport:
    groups: dict[str, list[ManualMeasureBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualMeasureBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualMeasureBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualMeasureBatchDesk:
    """Moves manual measure batches through their life cycle and keeps a journal of what it did."""

    store: ManualMeasureBatchStore
    validator: ManualMeasureBatchValidator
    clock: Clock
    journal: list[str]
    engine: ManualMeasureBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualMeasureBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualMeasureBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual measure batch {code} not found")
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


def new_manual_measure_batch_desk(
    store: ManualMeasureBatchStore,
    clock: Clock,
    flags: Registry,
) -> ManualMeasureBatchDesk:
    return ManualMeasureBatchDesk(
        store=store,
        validator=default_manual_measure_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_measure_batch_engine(flags),
    )


def manual_measure_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_manual_measure_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_manual_measure_batch_code(code: str) -> str:
    """Puts a manual measure batch code in its canonical MMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMB-"):
        return clean
    return f"MMB-{clean.replace(' ', '-')}"


def manual_measure_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48827.0:
            break
        spent += amount
        accepted += 1
    return accepted
