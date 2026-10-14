"""Primary notebook groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class PrimaryNotebookGroupStatus(StrEnum):
    """Where a primary notebook group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryNotebookGroup:
    """A primary notebook group as the notebook team keeps it."""

    code: str
    title: str
    updated_at: int
    ends_at: int
    revision: int
    drift: float
    attempts: int
    row_count: int
    status: PrimaryNotebookGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryNotebookGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryNotebookGroupStatus) -> bool:
        match self.status:
            case PrimaryNotebookGroupStatus.IDLE:
                match next_:
                    case PrimaryNotebookGroupStatus.READY:
                        return True
                return False
            case PrimaryNotebookGroupStatus.WARMING:
                match next_:
                    case PrimaryNotebookGroupStatus.DRAINING | PrimaryNotebookGroupStatus.STOPPED:
                        return True
                return False
            case PrimaryNotebookGroupStatus.READY:
                match next_:
                    case PrimaryNotebookGroupStatus.DRAINING | PrimaryNotebookGroupStatus.STOPPED:
                        return True
                return False
            case PrimaryNotebookGroupStatus.DRAINING:
                return next_ == PrimaryNotebookGroupStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryNotebookGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary notebook group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'primary notebook group'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.ends_at) * float(self.updated_at), 2)

    def copy(self) -> PrimaryNotebookGroup:
        return PrimaryNotebookGroup(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            ends_at=self.ends_at,
            revision=self.revision,
            drift=self.drift,
            attempts=self.attempts,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_notebook_group(code: str, title: str) -> PrimaryNotebookGroup:
    """Starts a primary notebook group in status idle."""
    return PrimaryNotebookGroup(
        code=code,
        title=title,
        updated_at=0,
        ends_at=0,
        revision=0,
        drift=0.0,
        attempts=0,
        row_count=0,
        status=PrimaryNotebookGroupStatus.IDLE,
    )


class PrimaryNotebookGroupRule(Protocol):
    """A rule a primary notebook group must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryNotebookGroup) -> list[str]: ...


@dataclass
class PrimaryNotebookGroupUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryNotebookGroup) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryNotebookGroupRequiredCodeRule:
    message: str

    def check(self, item: PrimaryNotebookGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryNotebookGroupCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryNotebookGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryNotebookGroupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryNotebookGroup) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryNotebookGroupValidator:
    """Runs every rule of a primary notebook group."""

    rules: list[PrimaryNotebookGroupRule]

    def validate(self, item: PrimaryNotebookGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryNotebookGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryNotebookGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_notebook_group_validator() -> PrimaryNotebookGroupValidator:
    return PrimaryNotebookGroupValidator(
        rules=[PrimaryNotebookGroupUpdatedAtRangeRule(min=255, max=3600), PrimaryNotebookGroupRequiredCodeRule(message="primary notebook group needs this field"), PrimaryNotebookGroupCodeLengthRule(max_length=120), PrimaryNotebookGroupEndsAtRangeRule(min=120, max=1000)],
    )


class PrimaryNotebookGroupStore(Protocol):
    """Keeps primary notebook groups by code."""

    def find(self, code: str) -> PrimaryNotebookGroup | None: ...

    def save(self, item: PrimaryNotebookGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryNotebookGroup]: ...


@dataclass
class MemoryPrimaryNotebookGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryNotebookGroup]
    order: list[str]

    def find(self, code: str) -> PrimaryNotebookGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryNotebookGroup) -> None:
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

    def list(self) -> list[PrimaryNotebookGroup]:
        out: list[PrimaryNotebookGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_notebook_group_store() -> PrimaryNotebookGroupStore:
    return MemoryPrimaryNotebookGroupStore(items={}, order=[])


@dataclass
class CachedPrimaryNotebookGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryNotebookGroupStore
    entries: dict[str, PrimaryNotebookGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryNotebookGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryNotebookGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryNotebookGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryNotebookGroup]:
        return self.inner.list()


def new_cached_primary_notebook_group_store(
    inner: MemoryPrimaryNotebookGroupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryNotebookGroupStore:
    return CachedPrimaryNotebookGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryNotebookGroupQuery:
    """Selects primary notebook groups. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryNotebookGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryNotebookGroup]) -> list[PrimaryNotebookGroup]:
        matched: list[PrimaryNotebookGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_notebook_groups(
    store: PrimaryNotebookGroupStore,
    query: PrimaryNotebookGroupQuery,
) -> list[PrimaryNotebookGroup]:
    return query.apply(store.list())


class PrimaryNotebookGroupModifier(Protocol):
    """One step of the primary notebook group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryNotebookGroup, value: float) -> float: ...


@dataclass
class TitlePrimaryNotebookGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryNotebookGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPrimaryNotebookGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryNotebookGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryNotebookGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryNotebookGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryNotebookGroupUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: PrimaryNotebookGroup, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PrimaryNotebookGroupEngine:
    """Runs the primary notebook group steps in order and keeps a trace of each."""

    steps: list[PrimaryNotebookGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryNotebookGroup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryNotebookGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_notebook_group_engine(flags: Registry) -> PrimaryNotebookGroupEngine:
    return PrimaryNotebookGroupEngine(
        steps=[TitlePrimaryNotebookGroupAdjuster(factors={"west": 1.06, "south": 1.34, "retail": 0.74}), TieredPrimaryNotebookGroupAdjuster(bounds=[3146.0, 8481.0, 8516.0, 9240.0], rates=[1.2, 0.88, 0.97, 0.91]), FlaggedPrimaryNotebookGroupAdjuster(flags=flags, flag="primary-notebook-group-regional", percent=-2.0), PrimaryNotebookGroupUpdatedAtOffsetAdjuster(weight=0.22)],
        trace=[],
        floor=0.6,
        ceiling=40858.8,
    )


@dataclass
class PrimaryNotebookGroupView:
    """How screens and exports show a primary notebook group."""

    code: str
    title: str
    updated_at_text: str
    ends_at_text: str
    revision_text: str
    drift_text: str
    attempts: str
    row_count: str
    status_label: str


def to_primary_notebook_group_view(item: PrimaryNotebookGroup) -> PrimaryNotebookGroupView:
    return PrimaryNotebookGroupView(
        code=item.code,
        title=item.title,
        updated_at_text=str(item.updated_at),
        ends_at_text=str(item.ends_at),
        revision_text=str(item.revision),
        drift_text=format(item.drift, ".2f"),
        attempts=str(item.attempts),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_primary_notebook_group_views(items: list[PrimaryNotebookGroup]) -> list[PrimaryNotebookGroupView]:
    views: list[PrimaryNotebookGroupView] = []
    for item in items:
        views.append(to_primary_notebook_group_view(item))
    return views


def sum_primary_notebook_group_view(view: PrimaryNotebookGroupView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_ends_at = int(view.ends_at_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_updated_at) + float(parsed_ends_at) + float(parsed_revision)


@dataclass
class PrimaryNotebookGroupDesk:
    """Moves primary notebook groups through their life cycle and keeps a journal of what it did."""

    store: PrimaryNotebookGroupStore
    validator: PrimaryNotebookGroupValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryNotebookGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary notebook group {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryNotebookGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary notebook group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryNotebookGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary notebook group {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_notebook_group_desk(
    store: PrimaryNotebookGroupStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryNotebookGroupDesk:
    return PrimaryNotebookGroupDesk(
        store=store,
        validator=default_primary_notebook_group_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_notebook_group_engine(flags),
    )


def primary_notebook_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def primary_notebook_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_notebook_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16237.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16237.0:
            break
        spent += amount
        accepted += 1
    return accepted
