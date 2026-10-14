"""Cell run ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunLedgerStatus(StrEnum):
    """Where a cell run ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunLedger:
    """A cell run ledger. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    model_id: str
    column: str
    ceiling: float
    country: str
    starts_at: int
    status: CellRunLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunLedgerStatus) -> bool:
        match self.status:
            case CellRunLedgerStatus.DRAFT:
                match next_:
                    case CellRunLedgerStatus.CLOSED:
                        return True
                return False
            case CellRunLedgerStatus.PENDING:
                match next_:
                    case CellRunLedgerStatus.CLOSED:
                        return True
                return False
            case CellRunLedgerStatus.ACTIVE:
                return next_ == CellRunLedgerStatus.SUSPENDED or next_ == CellRunLedgerStatus.CLOSED
            case CellRunLedgerStatus.SUSPENDED:
                match next_:
                    case CellRunLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'cell run ledger'} {self.code}"

    def effective_value(self) -> float:
        return round(self.ratio + float(self.starts_at), 2)

    def copy(self) -> CellRunLedger:
        return CellRunLedger(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            model_id=self.model_id,
            column=self.column,
            ceiling=self.ceiling,
            country=self.country,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cell_run_ledger(code: str, label: str) -> CellRunLedger:
    """Starts a cell run ledger in status draft."""
    return CellRunLedger(
        code=code,
        label=label,
        ratio=0.0,
        model_id="",
        column="",
        ceiling=0.0,
        country="",
        starts_at=0,
        status=CellRunLedgerStatus.DRAFT,
    )


class CellRunLedgerRule(Protocol):
    """A rule a cell run ledger must pass. Check returns its problems, or none."""

    def check(self, item: CellRunLedger) -> list[str]: ...


@dataclass
class CellRunLedgerRequiredModelIdRule:
    message: str

    def check(self, item: CellRunLedger) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunLedgerCodePrefixRule:
    prefix: str

    def check(self, item: CellRunLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunLedgerRatioRangeRule:
    min: float
    max: float

    def check(self, item: CellRunLedger) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class CellRunLedgerValidator:
    """Runs every rule of a cell run ledger."""

    rules: list[CellRunLedgerRule]

    def validate(self, item: CellRunLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_ledger_validator() -> CellRunLedgerValidator:
    return CellRunLedgerValidator(
        rules=[CellRunLedgerRequiredModelIdRule(message="cell run ledger needs this field"), CellRunLedgerCodePrefixRule(prefix="X"), CellRunLedgerRatioRangeRule(min=4.1, max=890.4)],
    )


class CellRunLedgerStore(Protocol):
    """Keeps cell run ledgers by code."""

    def find(self, code: str) -> CellRunLedger | None: ...

    def save(self, item: CellRunLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunLedger]: ...


@dataclass
class MemoryCellRunLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunLedger]
    order: list[str]

    def find(self, code: str) -> CellRunLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunLedger) -> None:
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

    def list(self) -> list[CellRunLedger]:
        out: list[CellRunLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_ledger_store() -> CellRunLedgerStore:
    return MemoryCellRunLedgerStore(items={}, order=[])


@dataclass
class CachedCellRunLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunLedgerStore
    entries: dict[str, CellRunLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunLedger]:
        return self.inner.list()


def new_cached_cell_run_ledger_store(inner: MemoryCellRunLedgerStore, ttl: int, clock: Clock) -> CellRunLedgerStore:
    return CachedCellRunLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunLedgerQuery:
    """Selects cell run ledgers. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunLedger]) -> list[CellRunLedger]:
        matched: list[CellRunLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_ledgers(store: CellRunLedgerStore, query: CellRunLedgerQuery) -> list[CellRunLedger]:
    return query.apply(store.list())


class CellRunLedgerStep(Protocol):
    """One step of the cell run ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunLedger, value: float) -> float: ...


@dataclass
class PercentCellRunLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunLedgerStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: CellRunLedger, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapCellRunLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCellRunLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCellRunLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCellRunLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunLedgerEngine:
    """Runs the cell run ledger steps in order and keeps a trace of each."""

    steps: list[CellRunLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunLedger) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CellRunLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_ledger_engine(flags: Registry) -> CellRunLedgerEngine:
    return CellRunLedgerEngine(
        steps=[PercentCellRunLedgerAdjuster(percent=14.3), CellRunLedgerStartsAtOffsetAdjuster(weight=0.72), CapCellRunLedgerAdjuster(cap=23789.0), RoundingCellRunLedgerAdjuster(step=5.0), FlaggedCellRunLedgerAdjuster(flags=flags, flag="cell-run-ledger-legacy", percent=-6.3), MinimumCellRunLedgerAdjuster(minimum=36.3)],
        trace=[],
        floor=0.4,
        ceiling=25168.0,
    )


@dataclass
class CellRunLedgerView:
    """How screens and exports show a cell run ledger."""

    code: str
    label_text: str
    ratio: str
    model_id: str
    column: str
    ceiling: str
    country: str
    starts_at: str
    status_label: str


def to_cell_run_ledger_view(item: CellRunLedger) -> CellRunLedgerView:
    return CellRunLedgerView(
        code=item.code,
        label_text=item.label,
        ratio=format(item.ratio, ".2f"),
        model_id=item.model_id,
        column=item.column,
        ceiling=format(item.ceiling, ".2f"),
        country=item.country,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_ledger_views(items: list[CellRunLedger]) -> list[CellRunLedgerView]:
    views: list[CellRunLedgerView] = []
    for item in items:
        views.append(to_cell_run_ledger_view(item))
    return views


def sum_cell_run_ledger_view(view: CellRunLedgerView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at)
    return parsed_ratio + parsed_ceiling + float(parsed_starts_at)


@dataclass
class CellRunLedgerReport:
    """Totals of cell run ledgers by country."""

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


def build_cell_run_ledger_report(title: str, items: list[CellRunLedger], clock: Clock) -> CellRunLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return CellRunLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunLedgerService:
    """Moves cell run ledgers through their life cycle and keeps a journal of what it did."""

    store: CellRunLedgerStore
    validator: CellRunLedgerValidator
    clock: Clock
    journal: list[str]
    engine: CellRunLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_ledger_service(store: CellRunLedgerStore, clock: Clock, flags: Registry) -> CellRunLedgerService:
    return CellRunLedgerService(
        store=store,
        validator=default_cell_run_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_ledger_engine(flags),
    )


def probe_cell_run_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_cell_run_ledger_code(code: str) -> str:
    """Puts a cell run ledger code in its canonical CRL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRL-"):
        return clean
    return f"CRL-{clean.replace(' ', '-')}"


def cell_run_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95655.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95655.0:
            break
        spent += amount
        accepted += 1
    return accepted
