"""Cell run milestones: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunMilestoneStatus(StrEnum):
    """Where a cell run milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CellRunMilestone:
    """The record of a cell run milestone and its current status."""

    code: str
    name: str
    source: str
    maximum: float
    margin: float
    pinned: bool
    label: str
    checksum: str
    revision: int
    status: CellRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CellRunMilestoneStatus) -> bool:
        match self.status:
            case CellRunMilestoneStatus.NEW:
                match next_:
                    case CellRunMilestoneStatus.RUNNING | CellRunMilestoneStatus.FAILED:
                        return True
                return False
            case CellRunMilestoneStatus.QUEUED:
                return next_ == CellRunMilestoneStatus.RUNNING or next_ == CellRunMilestoneStatus.FAILED
            case CellRunMilestoneStatus.RUNNING:
                return next_ == CellRunMilestoneStatus.DONE or next_ == CellRunMilestoneStatus.FAILED
            case CellRunMilestoneStatus.DONE:
                return next_ == CellRunMilestoneStatus.FAILED
        return False

    def move_to(self, next_: CellRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.revision) + self.margin, 2)

    def copy(self) -> CellRunMilestone:
        return CellRunMilestone(
            code=self.code,
            name=self.name,
            source=self.source,
            maximum=self.maximum,
            margin=self.margin,
            pinned=self.pinned,
            label=self.label,
            checksum=self.checksum,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cell_run_milestone(code: str, name: str) -> CellRunMilestone:
    """Starts a cell run milestone in status new."""
    return CellRunMilestone(
        code=code,
        name=name,
        source="",
        maximum=0.0,
        margin=0.0,
        pinned=False,
        label="",
        checksum="",
        revision=0,
        status=CellRunMilestoneStatus.NEW,
    )


class CellRunMilestoneRule(Protocol):
    """A rule a cell run milestone must pass. Check returns its problems, or none."""

    def check(self, item: CellRunMilestone) -> list[str]: ...


@dataclass
class CellRunMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: CellRunMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunMilestoneRequiredLabelRule:
    message: str

    def check(self, item: CellRunMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunMilestoneMarginRangeRule:
    min: float
    max: float

    def check(self, item: CellRunMilestone) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunMilestoneRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CellRunMilestone) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: CellRunMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunMilestoneValidator:
    """Runs every rule of a cell run milestone."""

    rules: list[CellRunMilestoneRule]

    def validate(self, item: CellRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_milestone_validator() -> CellRunMilestoneValidator:
    return CellRunMilestoneValidator(
        rules=[CellRunMilestoneLabelLengthRule(max_length=3600), CellRunMilestoneRequiredLabelRule(message="cell run milestone needs an entry"), CellRunMilestoneMarginRangeRule(min=4.1, max=2238.5), CellRunMilestoneRevisionRangeRule(min=32, max=64), CellRunMilestoneCodeLengthRule(max_length=120)],
    )


class CellRunMilestoneStore(Protocol):
    """Keeps cell run milestones by code."""

    def find(self, code: str) -> CellRunMilestone | None: ...

    def save(self, item: CellRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunMilestone]: ...


@dataclass
class MemoryCellRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunMilestone]
    order: list[str]

    def find(self, code: str) -> CellRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunMilestone) -> None:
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

    def list(self) -> list[CellRunMilestone]:
        out: list[CellRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_milestone_store() -> CellRunMilestoneStore:
    return MemoryCellRunMilestoneStore(items={}, order=[])


@dataclass
class CachedCellRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunMilestoneStore
    entries: dict[str, CellRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunMilestone]:
        return self.inner.list()


def new_cached_cell_run_milestone_store(
    inner: MemoryCellRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CellRunMilestoneStore:
    return CachedCellRunMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunMilestoneQuery:
    """Selects cell run milestones. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunMilestone]) -> list[CellRunMilestone]:
        matched: list[CellRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_milestones(store: CellRunMilestoneStore, query: CellRunMilestoneQuery) -> list[CellRunMilestone]:
    return query.apply(store.list())


class CellRunMilestoneFactor(Protocol):
    """One step of the cell run milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunMilestone, value: float) -> float: ...


@dataclass
class FlaggedCellRunMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceCellRunMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CellRunMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCellRunMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCellRunMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunMilestoneEngine:
    """Runs the cell run milestone steps in order and keeps a trace of each."""

    steps: list[CellRunMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CellRunMilestone) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cell_run_milestone_engine(flags: Registry) -> CellRunMilestoneEngine:
    return CellRunMilestoneEngine(
        steps=[FlaggedCellRunMilestoneAdjuster(flags=flags, flag="cell-run-milestone-batched", percent=-2.7), SourceCellRunMilestoneAdjuster(factors={"north": 0.96}), CapCellRunMilestoneAdjuster(cap=47884.0), MinimumCellRunMilestoneAdjuster(minimum=48.6)],
        trace=[],
        floor=4.4,
        ceiling=80875.6,
    )


@dataclass
class CellRunMilestoneReport:
    """Totals of cell run milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_cell_run_milestone_report(
    title: str,
    items: list[CellRunMilestone],
    clock: Clock,
) -> CellRunMilestoneReport:
    groups: dict[str, list[CellRunMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return CellRunMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunMilestoneCoordinator:
    """Moves cell run milestones through their life cycle and keeps a journal of what it did."""

    store: CellRunMilestoneStore
    validator: CellRunMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: CellRunMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run milestone {code} not found")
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


def new_cell_run_milestone_coordinator(
    store: CellRunMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> CellRunMilestoneCoordinator:
    return CellRunMilestoneCoordinator(
        store=store,
        validator=default_cell_run_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_milestone_engine(flags),
    )


def normalize_cell_run_milestone_code(code: str) -> str:
    """Puts a cell run milestone code in its canonical CRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRM-"):
        return clean
    return f"CRM-{clean.replace(' ', '-')}"


def cell_run_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def cell_run_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41679.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41679.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cell_run_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
