"""Export baselines: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportBaselineStatus(StrEnum):
    """Where a export baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExportBaseline:
    """One export baseline, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    revision: int
    active: bool
    status: ExportBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExportBaselineStatus) -> bool:
        match self.status:
            case ExportBaselineStatus.IDLE:
                return next_ == ExportBaselineStatus.STOPPED
            case ExportBaselineStatus.WARMING:
                match next_:
                    case ExportBaselineStatus.DRAINING | ExportBaselineStatus.STOPPED:
                        return True
                return False
            case ExportBaselineStatus.READY:
                return next_ == ExportBaselineStatus.DRAINING or next_ == ExportBaselineStatus.STOPPED
            case ExportBaselineStatus.DRAINING:
                match next_:
                    case ExportBaselineStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> ExportBaseline:
        return ExportBaseline(
            code=self.code,
            title=self.title,
            category=self.category,
            revision=self.revision,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_export_baseline(code: str, title: str) -> ExportBaseline:
    """Starts a export baseline in status idle."""
    return ExportBaseline(
        code=code,
        title=title,
        category="",
        revision=0,
        active=False,
        status=ExportBaselineStatus.IDLE,
    )


class ExportBaselineRule(Protocol):
    """A rule a export baseline must pass. Check returns its problems, or none."""

    def check(self, item: ExportBaseline) -> list[str]: ...


@dataclass
class ExportBaselineRequiredTitleRule:
    message: str

    def check(self, item: ExportBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportBaselineRequiredCodeRule:
    message: str

    def check(self, item: ExportBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportBaselineActiveGuardRule:
    limit: int

    def check(self, item: ExportBaseline) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class ExportBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ExportBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class ExportBaselineValidator:
    """Runs every rule of a export baseline."""

    rules: list[ExportBaselineRule]

    def validate(self, item: ExportBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_baseline_validator() -> ExportBaselineValidator:
    return ExportBaselineValidator(
        rules=[ExportBaselineRequiredTitleRule(message="export baseline needs an entry"), ExportBaselineRequiredCodeRule(message="export baseline needs this field"), ExportBaselineActiveGuardRule(limit=86400), ExportBaselineAllowedTitleRule(allowed=[])],
    )


class ExportBaselineStore(Protocol):
    """Keeps export baselines by code."""

    def find(self, code: str) -> ExportBaseline | None: ...

    def save(self, item: ExportBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportBaseline]: ...


@dataclass
class MemoryExportBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportBaseline]
    order: list[str]

    def find(self, code: str) -> ExportBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportBaseline) -> None:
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

    def list(self) -> list[ExportBaseline]:
        out: list[ExportBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_baseline_store() -> ExportBaselineStore:
    return MemoryExportBaselineStore(items={}, order=[])


@dataclass
class CachedExportBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportBaselineStore
    entries: dict[str, ExportBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportBaseline]:
        return self.inner.list()


def new_cached_export_baseline_store(
    inner: MemoryExportBaselineStore,
    ttl: int,
    clock: Clock,
) -> ExportBaselineStore:
    return CachedExportBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportBaselineQuery:
    """Selects export baselines. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportBaseline) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportBaseline]) -> list[ExportBaseline]:
        matched: list[ExportBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_baselines(store: ExportBaselineStore, query: ExportBaselineQuery) -> list[ExportBaseline]:
    return query.apply(store.list())


class ExportBaselineFactor(Protocol):
    """One step of the export baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportBaseline, value: float) -> float: ...


@dataclass
class FlaggedExportBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExportBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportBaselineRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ExportBaseline, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ExportBaselineEngine:
    """Runs the export baseline steps in order and keeps a trace of each."""

    steps: list[ExportBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExportBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_export_baseline_engine(flags: Registry) -> ExportBaselineEngine:
    return ExportBaselineEngine(
        steps=[FlaggedExportBaselineAdjuster(flags=flags, flag="export-baseline-global", percent=-9.8), CapExportBaselineAdjuster(cap=12635.0), ExportBaselineRevisionOffsetAdjuster(weight=1.93)],
        trace=[],
        floor=4.1,
        ceiling=39748.8,
    )


@dataclass
class ExportBaselineReport:
    """Totals of export baselines by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_export_baseline_report(title: str, items: list[ExportBaseline], clock: Clock) -> ExportBaselineReport:
    groups: dict[str, list[ExportBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExportBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportBaselineCoordinator:
    """Moves export baselines through their life cycle and keeps a journal of what it did."""

    store: ExportBaselineStore
    validator: ExportBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ExportBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export baseline {code} not found")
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


def new_export_baseline_coordinator(
    store: ExportBaselineStore,
    clock: Clock,
    flags: Registry,
) -> ExportBaselineCoordinator:
    return ExportBaselineCoordinator(
        store=store,
        validator=default_export_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_export_baseline_engine(flags),
    )


def export_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94889.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94889.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_export_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
