"""Cell run batches: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunBatchStatus(StrEnum):
    """Where a cell run batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CellRunBatch:
    """One cell run batch, with what the planners need to act on it."""

    code: str
    label: str
    checksum: str
    archived: bool
    ceiling: float
    version: int
    duration_minutes: int
    rate: float
    description: str
    amount: float
    status: CellRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunBatchStatus) -> bool:
        match self.status:
            case CellRunBatchStatus.CREATED:
                return next_ == CellRunBatchStatus.PUBLISHED or next_ == CellRunBatchStatus.RETIRED
            case CellRunBatchStatus.VALIDATED:
                return next_ == CellRunBatchStatus.RETIRED
            case CellRunBatchStatus.PUBLISHED:
                match next_:
                    case CellRunBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'cell run batch'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.version) * self.ceiling, 2)

    def copy(self) -> CellRunBatch:
        return CellRunBatch(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            archived=self.archived,
            ceiling=self.ceiling,
            version=self.version,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            description=self.description,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cell_run_batch(code: str, label: str) -> CellRunBatch:
    """Starts a cell run batch in status created."""
    return CellRunBatch(
        code=code,
        label=label,
        checksum="",
        archived=False,
        ceiling=0.0,
        version=0,
        duration_minutes=0,
        rate=0.0,
        description="",
        amount=0.0,
        status=CellRunBatchStatus.CREATED,
    )


class CellRunBatchRule(Protocol):
    """A rule a cell run batch must pass. Check returns its problems, or none."""

    def check(self, item: CellRunBatch) -> list[str]: ...


@dataclass
class CellRunBatchCodeLengthRule:
    max_length: int

    def check(self, item: CellRunBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunBatchCeilingRangeRule:
    min: float
    max: float

    def check(self, item: CellRunBatch) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CellRunBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class CellRunBatchDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CellRunBatch) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunBatchRateRangeRule:
    min: float
    max: float

    def check(self, item: CellRunBatch) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CellRunBatchValidator:
    """Runs every rule of a cell run batch."""

    rules: list[CellRunBatchRule]

    def validate(self, item: CellRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_batch_validator() -> CellRunBatchValidator:
    return CellRunBatchValidator(
        rules=[CellRunBatchCodeLengthRule(max_length=64), CellRunBatchCeilingRangeRule(min=4.1, max=716.7), CellRunBatchAllowedCodeRule(allowed=["tiered"]), CellRunBatchDurationMinutesRangeRule(min=32, max=120), CellRunBatchRateRangeRule(min=9.0, max=3678.5)],
    )


class CellRunBatchStore(Protocol):
    """Keeps cell run batches by code."""

    def find(self, code: str) -> CellRunBatch | None: ...

    def save(self, item: CellRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunBatch]: ...


@dataclass
class MemoryCellRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunBatch]
    order: list[str]

    def find(self, code: str) -> CellRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunBatch) -> None:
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

    def list(self) -> list[CellRunBatch]:
        out: list[CellRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_batch_store() -> CellRunBatchStore:
    return MemoryCellRunBatchStore(items={}, order=[])


@dataclass
class CachedCellRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunBatchStore
    entries: dict[str, CellRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunBatch]:
        return self.inner.list()


def new_cached_cell_run_batch_store(inner: MemoryCellRunBatchStore, ttl: int, clock: Clock) -> CellRunBatchStore:
    return CachedCellRunBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunBatchQuery:
    """Selects cell run batches. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunBatch]) -> list[CellRunBatch]:
        matched: list[CellRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_batches(store: CellRunBatchStore, query: CellRunBatchQuery) -> list[CellRunBatch]:
    return query.apply(store.list())


class CellRunBatchFactor(Protocol):
    """One step of the cell run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunBatch, value: float) -> float: ...


@dataclass
class LabelCellRunBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CellRunBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CellRunBatchAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CellRunBatch, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class PercentCellRunBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCellRunBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCellRunBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCellRunBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunBatchEngine:
    """Runs the cell run batch steps in order and keeps a trace of each."""

    steps: list[CellRunBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CellRunBatch) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[CellRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cell_run_batch_engine(flags: Registry) -> CellRunBatchEngine:
    return CellRunBatchEngine(
        steps=[LabelCellRunBatchAdjuster(factors={"retail": 1.32, "central": 1.2}), CellRunBatchAmountOffsetAdjuster(weight=0.05), PercentCellRunBatchAdjuster(percent=-16.9), FlaggedCellRunBatchAdjuster(flags=flags, flag="cell-run-batch-rolling", percent=6.6), TieredCellRunBatchAdjuster(bounds=[1534.0, 2332.0, 5291.0, 7555.0], rates=[0.88, 1.13, 1.15, 0.82]), RoundingCellRunBatchAdjuster(step=0.1)],
        trace=[],
        floor=3.0,
        ceiling=9024.5,
    )


@dataclass
class CellRunBatchView:
    """How screens and exports show a cell run batch."""

    code: str
    label: str
    checksum: str
    archived_text: str
    ceiling: str
    version_text: str
    duration_minutes: str
    rate_text: str
    description: str
    amount: str
    status_label: str


def to_cell_run_batch_view(item: CellRunBatch) -> CellRunBatchView:
    return CellRunBatchView(
        code=item.code,
        label=truncate(item.label, 80),
        checksum=truncate(item.checksum, 120),
        archived_text=f"{item.archived}",
        ceiling=format(item.ceiling, ".2f"),
        version_text=str(item.version),
        duration_minutes=str(item.duration_minutes),
        rate_text=format(item.rate, ".2f"),
        description=truncate(item.description, 120),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_batch_views(items: list[CellRunBatch]) -> list[CellRunBatchView]:
    views: list[CellRunBatchView] = []
    for item in items:
        views.append(to_cell_run_batch_view(item))
    return views


def sum_cell_run_batch_view(view: CellRunBatchView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_version = int(view.version_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_ceiling + float(parsed_version) + float(parsed_duration_minutes)


@dataclass
class CellRunBatchReport:
    """Totals of cell run batches by label."""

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


def build_cell_run_batch_report(title: str, items: list[CellRunBatch], clock: Clock) -> CellRunBatchReport:
    groups: dict[str, list[CellRunBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return CellRunBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunBatchDesk:
    """Moves cell run batches through their life cycle and keeps a journal of what it did."""

    store: CellRunBatchStore
    validator: CellRunBatchValidator
    clock: Clock
    journal: list[str]
    engine: CellRunBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run batch {code} not found")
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


def new_cell_run_batch_desk(store: CellRunBatchStore, clock: Clock, flags: Registry) -> CellRunBatchDesk:
    return CellRunBatchDesk(
        store=store,
        validator=default_cell_run_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_batch_engine(flags),
    )


def classify_cell_run_batch(score: float) -> str:
    """Names the band a cell run batch score falls in."""
    if score < 31.5:
        return "high"
    if score < 63.4:
        return "critical"
    if score < 72.1:
        return "low"
    return "watch"


def cell_run_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68828.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68828.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cell_run_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def cell_run_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
