"""Notebook groups: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.manifests.cell_run_budget import classify_cell_run_budget
from acme_data.domains.notebooks.cell_run.manifests.cell_run_manifest import CellRunManifest
from acme_data.domains.notebooks.notebook.rollup.notebook_draft import NotebookDraft, notebook_draft_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookGroupStatus(StrEnum):
    """Where a notebook group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class NotebookGroup:
    """One notebook group, with what the planners need to act on it."""

    code: str
    name: str
    amount: float
    attempts: int
    unit: str
    updated_at: int
    ceiling: float
    country: str
    limit: int
    label: str
    expires_at: int
    status: NotebookGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookGroupStatus) -> bool:
        match self.status:
            case NotebookGroupStatus.REQUESTED:
                match next_:
                    case NotebookGroupStatus.EXPIRED:
                        return True
                return False
            case NotebookGroupStatus.GRANTED:
                match next_:
                    case NotebookGroupStatus.REVOKED | NotebookGroupStatus.EXPIRED:
                        return True
                return False
            case NotebookGroupStatus.REVOKED:
                match next_:
                    case NotebookGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'notebook group'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.ceiling + self.amount, 2)

    def copy(self) -> NotebookGroup:
        return NotebookGroup(
            code=self.code,
            name=self.name,
            amount=self.amount,
            attempts=self.attempts,
            unit=self.unit,
            updated_at=self.updated_at,
            ceiling=self.ceiling,
            country=self.country,
            limit=self.limit,
            label=self.label,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_notebook_group(code: str, name: str) -> NotebookGroup:
    """Starts a notebook group in status requested."""
    return NotebookGroup(
        code=code,
        name=name,
        amount=0.0,
        attempts=0,
        unit="",
        updated_at=0,
        ceiling=0.0,
        country="",
        limit=0,
        label="",
        expires_at=0,
        status=NotebookGroupStatus.REQUESTED,
    )


class NotebookGroupRule(Protocol):
    """A rule a notebook group must pass. Check returns its problems, or none."""

    def check(self, item: NotebookGroup) -> list[str]: ...


@dataclass
class NotebookGroupRequiredUnitRule:
    message: str

    def check(self, item: NotebookGroup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookGroupCountryLengthRule:
    max_length: int

    def check(self, item: NotebookGroup) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookGroupNameLengthRule:
    max_length: int

    def check(self, item: NotebookGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookGroupValidator:
    """Runs every rule of a notebook group."""

    rules: list[NotebookGroupRule]

    def validate(self, item: NotebookGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_group_validator() -> NotebookGroupValidator:
    return NotebookGroupValidator(
        rules=[NotebookGroupRequiredUnitRule(message="notebook group needs an entry"), NotebookGroupCountryLengthRule(max_length=1000), NotebookGroupNameLengthRule(max_length=16)],
    )


class NotebookGroupStore(Protocol):
    """Keeps notebook groups by code."""

    def find(self, code: str) -> NotebookGroup | None: ...

    def save(self, item: NotebookGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookGroup]: ...


@dataclass
class MemoryNotebookGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookGroup]
    order: list[str]

    def find(self, code: str) -> NotebookGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookGroup) -> None:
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

    def list(self) -> list[NotebookGroup]:
        out: list[NotebookGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_group_store() -> NotebookGroupStore:
    return MemoryNotebookGroupStore(items={}, order=[])


@dataclass
class CachedNotebookGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookGroupStore
    entries: dict[str, NotebookGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookGroup]:
        return self.inner.list()


def new_cached_notebook_group_store(inner: MemoryNotebookGroupStore, ttl: int, clock: Clock) -> NotebookGroupStore:
    return CachedNotebookGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookGroupQuery:
    """Selects notebook groups. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookGroup]) -> list[NotebookGroup]:
        matched: list[NotebookGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_groups(store: NotebookGroupStore, query: NotebookGroupQuery) -> list[NotebookGroup]:
    return query.apply(store.list())


class NotebookGroupStep(Protocol):
    """One step of the notebook group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookGroup, value: float) -> float: ...


@dataclass
class MinimumNotebookGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingNotebookGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitNotebookGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: NotebookGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredNotebookGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedNotebookGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookGroupLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: NotebookGroup, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class NotebookGroupEngine:
    """Runs the notebook group steps in order and keeps a trace of each."""

    steps: list[NotebookGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookGroup) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[NotebookGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_group_engine(flags: Registry) -> NotebookGroupEngine:
    return NotebookGroupEngine(
        steps=[MinimumNotebookGroupAdjuster(minimum=47.1), RoundingNotebookGroupAdjuster(step=0.5), UnitNotebookGroupAdjuster(factors={"south": 0.91}), TieredNotebookGroupAdjuster(bounds=[2570.0, 6986.0], rates=[0.91, 1.07]), FlaggedNotebookGroupAdjuster(flags=flags, flag="notebook-group-adaptive", percent=7.4), NotebookGroupLimitOffsetAdjuster(weight=0.42)],
        trace=[],
        floor=2.2,
        ceiling=42889.2,
    )


@dataclass
class NotebookGroupReport:
    """Totals of notebook groups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_notebook_group_report(title: str, items: list[NotebookGroup], clock: Clock) -> NotebookGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return NotebookGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookGroupCoordinator:
    """Moves notebook groups through their life cycle and keeps a journal of what it did."""

    store: NotebookGroupStore
    validator: NotebookGroupValidator
    clock: Clock
    journal: list[str]
    engine: NotebookGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook group {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_group_coordinator(
    store: NotebookGroupStore,
    clock: Clock,
    flags: Registry,
) -> NotebookGroupCoordinator:
    return NotebookGroupCoordinator(
        store=store,
        validator=default_notebook_group_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_group_engine(flags),
    )


def notebook_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def notebook_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_notebook_group(score: float) -> str:
    """Names the band a notebook group score falls in."""
    if score < 48.1:
        return "watch"
    if score < 61.1:
        return "high"
    return "low"


def merge_notebook_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_notebook_drafts_for_group(items: list[NotebookDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_notebook_groups_from_draft(items: list[NotebookDraft]) -> list[NotebookGroup]:
    out: list[NotebookGroup] = []
    for item in items:
        derived = new_notebook_group(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_notebook_group(item: NotebookGroup) -> str:
    return notebook_draft_bucket(item.effective_volume())


def summarize_cell_run_manifests_for_group(items: list[CellRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_notebook_groups_from_manifest(items: list[CellRunManifest]) -> list[NotebookGroup]:
    out: list[NotebookGroup] = []
    for item in items:
        derived = new_notebook_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_notebook_group(item: NotebookGroup) -> str:
    return classify_cell_run_budget(item.effective_volume())
