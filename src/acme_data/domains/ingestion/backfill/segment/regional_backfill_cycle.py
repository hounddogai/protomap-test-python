"""Regional backfill cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalBackfillCycleStatus(StrEnum):
    """Where a regional backfill cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalBackfillCycle:
    """The record of a regional backfill cycle and its current status."""

    code: str
    title: str
    null_ratio: float
    locale: str
    label: str
    status: RegionalBackfillCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillCycleStatus) -> bool:
        match self.status:
            case RegionalBackfillCycleStatus.IDLE:
                match next_:
                    case RegionalBackfillCycleStatus.WARMING:
                        return True
                return False
            case RegionalBackfillCycleStatus.WARMING:
                return next_ == RegionalBackfillCycleStatus.STOPPED
            case RegionalBackfillCycleStatus.READY:
                match next_:
                    case RegionalBackfillCycleStatus.DRAINING | RegionalBackfillCycleStatus.STOPPED:
                        return True
                return False
            case RegionalBackfillCycleStatus.DRAINING:
                return next_ == RegionalBackfillCycleStatus.STOPPED
        return False

    def move_to(self, next_: RegionalBackfillCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional backfill cycle'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> RegionalBackfillCycle:
        return RegionalBackfillCycle(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            locale=self.locale,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_backfill_cycle(code: str, title: str) -> RegionalBackfillCycle:
    """Starts a regional backfill cycle in status idle."""
    return RegionalBackfillCycle(
        code=code,
        title=title,
        null_ratio=0.0,
        locale="",
        label="",
        status=RegionalBackfillCycleStatus.IDLE,
    )


class RegionalBackfillCycleRule(Protocol):
    """A rule a regional backfill cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBackfillCycle) -> list[str]: ...


@dataclass
class RegionalBackfillCycleRequiredLocaleRule:
    message: str

    def check(self, item: RegionalBackfillCycle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillCycleRequiredLabelRule:
    message: str

    def check(self, item: RegionalBackfillCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalBackfillCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class RegionalBackfillCycleRequiredCodeRule:
    message: str

    def check(self, item: RegionalBackfillCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillCycleLocaleLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillCycle) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillCycleValidator:
    """Runs every rule of a regional backfill cycle."""

    rules: list[RegionalBackfillCycleRule]

    def validate(self, item: RegionalBackfillCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalBackfillCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBackfillCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_backfill_cycle_validator() -> RegionalBackfillCycleValidator:
    return RegionalBackfillCycleValidator(
        rules=[RegionalBackfillCycleRequiredLocaleRule(message="regional backfill cycle needs an entry"), RegionalBackfillCycleRequiredLabelRule(message="regional backfill cycle needs a value"), RegionalBackfillCycleAllowedCodeRule(allowed=["lenient", "pending", "legacy"]), RegionalBackfillCycleRequiredCodeRule(message="regional backfill cycle needs a value"), RegionalBackfillCycleLocaleLengthRule(max_length=16)],
    )


class RegionalBackfillCycleStore(Protocol):
    """Keeps regional backfill cycles by code."""

    def find(self, code: str) -> RegionalBackfillCycle | None: ...

    def save(self, item: RegionalBackfillCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillCycle]: ...


@dataclass
class MemoryRegionalBackfillCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillCycle]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillCycle) -> None:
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

    def list(self) -> list[RegionalBackfillCycle]:
        out: list[RegionalBackfillCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_cycle_store() -> RegionalBackfillCycleStore:
    return MemoryRegionalBackfillCycleStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillCycleStore
    entries: dict[str, RegionalBackfillCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillCycle]:
        return self.inner.list()


def new_cached_regional_backfill_cycle_store(
    inner: MemoryRegionalBackfillCycleStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillCycleStore:
    return CachedRegionalBackfillCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillCycleQuery:
    """Selects regional backfill cycles. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillCycle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillCycle]) -> list[RegionalBackfillCycle]:
        matched: list[RegionalBackfillCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_cycles(
    store: RegionalBackfillCycleStore,
    query: RegionalBackfillCycleQuery,
) -> list[RegionalBackfillCycle]:
    return query.apply(store.list())


class RegionalBackfillCycleAdjuster(Protocol):
    """One step of the regional backfill cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalBackfillCycle, value: float) -> float: ...


@dataclass
class LocaleRegionalBackfillCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalBackfillCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRegionalBackfillCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalBackfillCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalBackfillCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalBackfillCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalBackfillCycleEngine:
    """Runs the regional backfill cycle steps in order and keeps a trace of each."""

    steps: list[RegionalBackfillCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalBackfillCycle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalBackfillCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_backfill_cycle_engine() -> RegionalBackfillCycleEngine:
    return RegionalBackfillCycleEngine(
        steps=[LocaleRegionalBackfillCycleAdjuster(factors={"online": 1.02}), MinimumRegionalBackfillCycleAdjuster(minimum=17.8), CapRegionalBackfillCycleAdjuster(cap=47722.0)],
        trace=[],
        floor=4.2,
        ceiling=45350.3,
    )


@dataclass
class RegionalBackfillCycleView:
    """How screens and exports show a regional backfill cycle."""

    code: str
    title: str
    null_ratio_text: str
    locale_text: str
    label: str
    status_label: str


def to_regional_backfill_cycle_view(item: RegionalBackfillCycle) -> RegionalBackfillCycleView:
    return RegionalBackfillCycleView(
        code=item.code,
        title=item.title,
        null_ratio_text=format(item.null_ratio, ".2f"),
        locale_text=item.locale,
        label=truncate(item.label, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_backfill_cycle_views(items: list[RegionalBackfillCycle]) -> list[RegionalBackfillCycleView]:
    views: list[RegionalBackfillCycleView] = []
    for item in items:
        views.append(to_regional_backfill_cycle_view(item))
    return views


def sum_regional_backfill_cycle_view(view: RegionalBackfillCycleView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_null_ratio


@dataclass
class RegionalBackfillCycleReport:
    """Totals of regional backfill cycles by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_backfill_cycle_report(
    title: str,
    items: list[RegionalBackfillCycle],
    clock: Clock,
) -> RegionalBackfillCycleReport:
    groups: dict[str, list[RegionalBackfillCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalBackfillCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RegionalBackfillCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalBackfillCycleWorkflow:
    """Moves regional backfill cycles through their life cycle and keeps a journal of what it did."""

    store: RegionalBackfillCycleStore
    validator: RegionalBackfillCycleValidator
    clock: Clock
    journal: list[str]
    engine: RegionalBackfillCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalBackfillCycleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalBackfillCycleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill cycle {code} not found")
        result = self.engine.run(item)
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


def new_regional_backfill_cycle_workflow(
    store: RegionalBackfillCycleStore,
    clock: Clock,
) -> RegionalBackfillCycleWorkflow:
    return RegionalBackfillCycleWorkflow(
        store=store,
        validator=default_regional_backfill_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_backfill_cycle_engine(),
    )


def classify_regional_backfill_cycle(score: float) -> str:
    """Names the band a regional backfill cycle score falls in."""
    if score < 34.5:
        return "medium"
    if score < 41.8:
        return "watch"
    if score < 94.9:
        return "elevated"
    return "high"


def regional_backfill_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20005.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20005.0:
            break
        spent += amount
        accepted += 1
    return accepted
