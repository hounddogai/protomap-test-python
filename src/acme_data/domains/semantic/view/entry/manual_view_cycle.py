"""Manual view cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualViewCycleStatus(StrEnum):
    """Where a manual view cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualViewCycle:
    """A manual view cycle. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    visible: bool
    null_ratio: float
    status: ManualViewCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualViewCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualViewCycleStatus) -> bool:
        match self.status:
            case ManualViewCycleStatus.PROPOSED:
                return next_ == ManualViewCycleStatus.APPROVED or next_ == ManualViewCycleStatus.WITHDRAWN
            case ManualViewCycleStatus.APPROVED:
                return next_ == ManualViewCycleStatus.REJECTED
            case ManualViewCycleStatus.REJECTED:
                return next_ == ManualViewCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualViewCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual view cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.null_ratio - float(self.freshness_hours), 2)

    def copy(self) -> ManualViewCycle:
        return ManualViewCycle(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_view_cycle(code: str, label: str) -> ManualViewCycle:
    """Starts a manual view cycle in status proposed."""
    return ManualViewCycle(
        code=code,
        label=label,
        freshness_hours=0,
        visible=False,
        null_ratio=0.0,
        status=ManualViewCycleStatus.PROPOSED,
    )


class ManualViewCycleRule(Protocol):
    """A rule a manual view cycle must pass. Check returns its problems, or none."""

    def check(self, item: ManualViewCycle) -> list[str]: ...


@dataclass
class ManualViewCycleRequiredLabelRule:
    message: str

    def check(self, item: ManualViewCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualViewCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualViewCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ManualViewCycleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualViewCycle) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualViewCycleLabelLengthRule:
    max_length: int

    def check(self, item: ManualViewCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualViewCycleCodeLengthRule:
    max_length: int

    def check(self, item: ManualViewCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualViewCycleValidator:
    """Runs every rule of a manual view cycle."""

    rules: list[ManualViewCycleRule]

    def validate(self, item: ManualViewCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualViewCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualViewCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_view_cycle_validator() -> ManualViewCycleValidator:
    return ManualViewCycleValidator(
        rules=[ManualViewCycleRequiredLabelRule(message="manual view cycle needs this field"), ManualViewCycleAllowedCodeRule(allowed=[]), ManualViewCycleFreshnessHoursRangeRule(min=32, max=120), ManualViewCycleLabelLengthRule(max_length=32), ManualViewCycleCodeLengthRule(max_length=3600)],
    )


class ManualViewCycleStore(Protocol):
    """Keeps manual view cycles by code."""

    def find(self, code: str) -> ManualViewCycle | None: ...

    def save(self, item: ManualViewCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualViewCycle]: ...


@dataclass
class MemoryManualViewCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualViewCycle]
    order: list[str]

    def find(self, code: str) -> ManualViewCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualViewCycle) -> None:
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

    def list(self) -> list[ManualViewCycle]:
        out: list[ManualViewCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_view_cycle_store() -> ManualViewCycleStore:
    return MemoryManualViewCycleStore(items={}, order=[])


@dataclass
class CachedManualViewCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualViewCycleStore
    entries: dict[str, ManualViewCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualViewCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualViewCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualViewCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualViewCycle]:
        return self.inner.list()


def new_cached_manual_view_cycle_store(
    inner: MemoryManualViewCycleStore,
    ttl: int,
    clock: Clock,
) -> ManualViewCycleStore:
    return CachedManualViewCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualViewCycleQuery:
    """Selects manual view cycles. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualViewCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualViewCycle]) -> list[ManualViewCycle]:
        matched: list[ManualViewCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_view_cycles(store: ManualViewCycleStore, query: ManualViewCycleQuery) -> list[ManualViewCycle]:
    return query.apply(store.list())


class ManualViewCycleModifier(Protocol):
    """One step of the manual view cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualViewCycle, value: float) -> float: ...


@dataclass
class MinimumManualViewCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualViewCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualViewCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualViewCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualViewCycleNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ManualViewCycle, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingManualViewCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualViewCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualViewCycleEngine:
    """Runs the manual view cycle steps in order and keeps a trace of each."""

    steps: list[ManualViewCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualViewCycle) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ManualViewCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_view_cycle_engine(flags: Registry) -> ManualViewCycleEngine:
    return ManualViewCycleEngine(
        steps=[MinimumManualViewCycleAdjuster(minimum=8.6), FlaggedManualViewCycleAdjuster(flags=flags, flag="manual-view-cycle-legacy", percent=-9.0), ManualViewCycleNullRatioOffsetAdjuster(weight=1.58), RoundingManualViewCycleAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=75342.4,
    )


@dataclass
class ManualViewCycleView:
    """How screens and exports show a manual view cycle."""

    code: str
    label_text: str
    freshness_hours: str
    visible_text: str
    null_ratio: str
    status_label: str


def to_manual_view_cycle_view(item: ManualViewCycle) -> ManualViewCycleView:
    return ManualViewCycleView(
        code=item.code,
        label_text=truncate(item.label, 120),
        freshness_hours=str(item.freshness_hours),
        visible_text=f"{item.visible}",
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_view_cycle_views(items: list[ManualViewCycle]) -> list[ManualViewCycleView]:
    views: list[ManualViewCycleView] = []
    for item in items:
        views.append(to_manual_view_cycle_view(item))
    return views


def sum_manual_view_cycle_view(view: ManualViewCycleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_freshness_hours) + parsed_null_ratio


@dataclass
class ManualViewCycleReport:
    """Totals of manual view cycles by label."""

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


def build_manual_view_cycle_report(title: str, items: list[ManualViewCycle], clock: Clock) -> ManualViewCycleReport:
    groups: dict[str, list[ManualViewCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualViewCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ManualViewCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualViewCycleWorkflow:
    """Moves manual view cycles through their life cycle and keeps a journal of what it did."""

    store: ManualViewCycleStore
    validator: ManualViewCycleValidator
    clock: Clock
    journal: list[str]
    engine: ManualViewCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual view cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualViewCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual view cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualViewCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual view cycle {code} not found")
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


def new_manual_view_cycle_workflow(
    store: ManualViewCycleStore,
    clock: Clock,
    flags: Registry,
) -> ManualViewCycleWorkflow:
    return ManualViewCycleWorkflow(
        store=store,
        validator=default_manual_view_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_view_cycle_engine(flags),
    )


def manual_view_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def manual_view_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94959.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94959.0:
            break
        spent += amount
        accepted += 1
    return accepted
