"""Cell run rollups: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.window.export_manifest import ExportManifest, export_manifest_weight
from acme_data.domains.notebooks.notebook.group.notebook_audit import NotebookAudit
from acme_data.domains.notebooks.notebook.group.notebook_group import notebook_group_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunRollupStatus(StrEnum):
    """Where a cell run rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunRollup:
    """A cell run rollup as the cell run team keeps it."""

    code: str
    name: str
    pinned: bool
    window_days: int
    source: str
    owner_team: str
    status: CellRunRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunRollupStatus) -> bool:
        match self.status:
            case CellRunRollupStatus.DRAFT:
                match next_:
                    case CellRunRollupStatus.PENDING:
                        return True
                return False
            case CellRunRollupStatus.PENDING:
                return next_ == CellRunRollupStatus.ACTIVE or next_ == CellRunRollupStatus.SUSPENDED
            case CellRunRollupStatus.ACTIVE:
                match next_:
                    case CellRunRollupStatus.SUSPENDED | CellRunRollupStatus.CLOSED:
                        return True
                return False
            case CellRunRollupStatus.SUSPENDED:
                return next_ == CellRunRollupStatus.CLOSED
        return False

    def move_to(self, next_: CellRunRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> CellRunRollup:
        return CellRunRollup(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            window_days=self.window_days,
            source=self.source,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cell_run_rollup(code: str, name: str) -> CellRunRollup:
    """Starts a cell run rollup in status draft."""
    return CellRunRollup(
        code=code,
        name=name,
        pinned=False,
        window_days=0,
        source="",
        owner_team="",
        status=CellRunRollupStatus.DRAFT,
    )


class CellRunRollupRule(Protocol):
    """A rule a cell run rollup must pass. Check returns its problems, or none."""

    def check(self, item: CellRunRollup) -> list[str]: ...


@dataclass
class CellRunRollupSourceLengthRule:
    max_length: int

    def check(self, item: CellRunRollup) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunRollupRequiredCodeRule:
    message: str

    def check(self, item: CellRunRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunRollupNameLengthRule:
    max_length: int

    def check(self, item: CellRunRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunRollupOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CellRunRollup) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunRollupRequiredSourceRule:
    message: str

    def check(self, item: CellRunRollup) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunRollupCodePrefixRule:
    prefix: str

    def check(self, item: CellRunRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunRollupValidator:
    """Runs every rule of a cell run rollup."""

    rules: list[CellRunRollupRule]

    def validate(self, item: CellRunRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_rollup_validator() -> CellRunRollupValidator:
    return CellRunRollupValidator(
        rules=[CellRunRollupSourceLengthRule(max_length=86400), CellRunRollupRequiredCodeRule(message="cell run rollup needs this field"), CellRunRollupNameLengthRule(max_length=16), CellRunRollupOwnerTeamLengthRule(max_length=16), CellRunRollupRequiredSourceRule(message="cell run rollup needs this field"), CellRunRollupCodePrefixRule(prefix="ACM")],
    )


class CellRunRollupStore(Protocol):
    """Keeps cell run rollups by code."""

    def find(self, code: str) -> CellRunRollup | None: ...

    def save(self, item: CellRunRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunRollup]: ...


@dataclass
class MemoryCellRunRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunRollup]
    order: list[str]

    def find(self, code: str) -> CellRunRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunRollup) -> None:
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

    def list(self) -> list[CellRunRollup]:
        out: list[CellRunRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_rollup_store() -> CellRunRollupStore:
    return MemoryCellRunRollupStore(items={}, order=[])


@dataclass
class CachedCellRunRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunRollupStore
    entries: dict[str, CellRunRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunRollup]:
        return self.inner.list()


def new_cached_cell_run_rollup_store(inner: MemoryCellRunRollupStore, ttl: int, clock: Clock) -> CellRunRollupStore:
    return CachedCellRunRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunRollupQuery:
    """Selects cell run rollups. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunRollup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunRollup]) -> list[CellRunRollup]:
        matched: list[CellRunRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_rollups(store: CellRunRollupStore, query: CellRunRollupQuery) -> list[CellRunRollup]:
    return query.apply(store.list())


class CellRunRollupAdjuster(Protocol):
    """One step of the cell run rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunRollup, value: float) -> float: ...


@dataclass
class PercentCellRunRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCellRunRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCellRunRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CellRunRollupEngine:
    """Runs the cell run rollup steps in order and keeps a trace of each."""

    steps: list[CellRunRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CellRunRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cell_run_rollup_engine(flags: Registry) -> CellRunRollupEngine:
    return CellRunRollupEngine(
        steps=[PercentCellRunRollupAdjuster(percent=-8.9), FlaggedCellRunRollupAdjuster(flags=flags, flag="cell-run-rollup-manual", percent=-5.0), CapCellRunRollupAdjuster(cap=40387.0)],
        trace=[],
        floor=3.2,
        ceiling=3742.0,
    )


@dataclass
class CellRunRollupView:
    """How screens and exports show a cell run rollup."""

    code: str
    name: str
    pinned: str
    window_days: str
    source: str
    owner_team: str
    status_label: str


def to_cell_run_rollup_view(item: CellRunRollup) -> CellRunRollupView:
    return CellRunRollupView(
        code=item.code,
        name=truncate(item.name, 120),
        pinned=f"{item.pinned}",
        window_days=str(item.window_days),
        source=item.source,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_rollup_views(items: list[CellRunRollup]) -> list[CellRunRollupView]:
    views: list[CellRunRollupView] = []
    for item in items:
        views.append(to_cell_run_rollup_view(item))
    return views


def sum_cell_run_rollup_view(view: CellRunRollupView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class CellRunRollupReport:
    """Totals of cell run rollups by source."""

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


def build_cell_run_rollup_report(title: str, items: list[CellRunRollup], clock: Clock) -> CellRunRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CellRunRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunRollupCoordinator:
    """Moves cell run rollups through their life cycle and keeps a journal of what it did."""

    store: CellRunRollupStore
    validator: CellRunRollupValidator
    clock: Clock
    journal: list[str]
    engine: CellRunRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run rollup {code} not found")
        result = self.engine.evaluate(item)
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


def new_cell_run_rollup_coordinator(
    store: CellRunRollupStore,
    clock: Clock,
    flags: Registry,
) -> CellRunRollupCoordinator:
    return CellRunRollupCoordinator(
        store=store,
        validator=default_cell_run_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_rollup_engine(flags),
    )


def normalize_cell_run_rollup_code(code: str) -> str:
    """Puts a cell run rollup code in its canonical CRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRR-"):
        return clean
    return f"CRR-{clean.replace(' ', '-')}"


def cell_run_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cell_run_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5961.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5961.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_cell_run_rollup(score: float) -> str:
    """Names the band a cell run rollup score falls in."""
    if score < 15.8:
        return "medium"
    if score < 20.5:
        return "watch"
    if score < 66.6:
        return "ok"
    if score < 73.0:
        return "high"
    return "minimal"


def summarize_notebook_audits_for_rollup(items: list[NotebookAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_cell_run_rollups_from_audit(items: list[NotebookAudit]) -> list[CellRunRollup]:
    out: list[CellRunRollup] = []
    for item in items:
        derived = new_cell_run_rollup(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_cell_run_rollup(item: CellRunRollup) -> str:
    return notebook_group_bucket(item.measured_value())


def summarize_export_manifests_for_rollup(items: list[ExportManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cell_run_rollups_from_manifest(items: list[ExportManifest]) -> list[CellRunRollup]:
    out: list[CellRunRollup] = []
    for item in items:
        derived = new_cell_run_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_cell_run_rollup_extra(item: CellRunRollup) -> float:
    return export_manifest_weight(2, True)
