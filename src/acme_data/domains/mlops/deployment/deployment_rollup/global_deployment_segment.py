"""Global deployment segments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalDeploymentSegmentStatus(StrEnum):
    """Where a global deployment segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalDeploymentSegment:
    """A global deployment segment. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    weight: float
    revision: int
    status: GlobalDeploymentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeploymentSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeploymentSegmentStatus) -> bool:
        match self.status:
            case GlobalDeploymentSegmentStatus.IDLE:
                match next_:
                    case GlobalDeploymentSegmentStatus.STOPPED:
                        return True
                return False
            case GlobalDeploymentSegmentStatus.WARMING:
                return next_ == GlobalDeploymentSegmentStatus.STOPPED
            case GlobalDeploymentSegmentStatus.READY:
                match next_:
                    case GlobalDeploymentSegmentStatus.DRAINING | GlobalDeploymentSegmentStatus.STOPPED:
                        return True
                return False
            case GlobalDeploymentSegmentStatus.DRAINING:
                return next_ == GlobalDeploymentSegmentStatus.STOPPED
        return False

    def move_to(self, next_: GlobalDeploymentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global deployment segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'global deployment segment'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.revision) - self.weight, 2)

    def copy(self) -> GlobalDeploymentSegment:
        return GlobalDeploymentSegment(
            code=self.code,
            name=self.name,
            title=self.title,
            weight=self.weight,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_deployment_segment(code: str, name: str) -> GlobalDeploymentSegment:
    """Starts a global deployment segment in status idle."""
    return GlobalDeploymentSegment(
        code=code,
        name=name,
        title="",
        weight=0.0,
        revision=0,
        status=GlobalDeploymentSegmentStatus.IDLE,
    )


class GlobalDeploymentSegmentRule(Protocol):
    """A rule a global deployment segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeploymentSegment) -> list[str]: ...


@dataclass
class GlobalDeploymentSegmentTitleLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GlobalDeploymentSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class GlobalDeploymentSegmentNameLengthRule:
    max_length: int

    def check(self, item: GlobalDeploymentSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeploymentSegmentValidator:
    """Runs every rule of a global deployment segment."""

    rules: list[GlobalDeploymentSegmentRule]

    def validate(self, item: GlobalDeploymentSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeploymentSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeploymentSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_deployment_segment_validator() -> GlobalDeploymentSegmentValidator:
    return GlobalDeploymentSegmentValidator(
        rules=[GlobalDeploymentSegmentTitleLengthRule(max_length=255), GlobalDeploymentSegmentAllowedTitleRule(allowed=["global", "seasonal"]), GlobalDeploymentSegmentNameLengthRule(max_length=80)],
    )


class GlobalDeploymentSegmentStore(Protocol):
    """Keeps global deployment segments by code."""

    def find(self, code: str) -> GlobalDeploymentSegment | None: ...

    def save(self, item: GlobalDeploymentSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeploymentSegment]: ...


@dataclass
class MemoryGlobalDeploymentSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeploymentSegment]
    order: list[str]

    def find(self, code: str) -> GlobalDeploymentSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeploymentSegment) -> None:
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

    def list(self) -> list[GlobalDeploymentSegment]:
        out: list[GlobalDeploymentSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_deployment_segment_store() -> GlobalDeploymentSegmentStore:
    return MemoryGlobalDeploymentSegmentStore(items={}, order=[])


@dataclass
class CachedGlobalDeploymentSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeploymentSegmentStore
    entries: dict[str, GlobalDeploymentSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeploymentSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeploymentSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeploymentSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeploymentSegment]:
        return self.inner.list()


def new_cached_global_deployment_segment_store(
    inner: MemoryGlobalDeploymentSegmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeploymentSegmentStore:
    return CachedGlobalDeploymentSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeploymentSegmentQuery:
    """Selects global deployment segments. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeploymentSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeploymentSegment]) -> list[GlobalDeploymentSegment]:
        matched: list[GlobalDeploymentSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_deployment_segments(
    store: GlobalDeploymentSegmentStore,
    query: GlobalDeploymentSegmentQuery,
) -> list[GlobalDeploymentSegment]:
    return query.apply(store.list())


class GlobalDeploymentSegmentModifier(Protocol):
    """One step of the global deployment segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float: ...


@dataclass
class GlobalDeploymentSegmentRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapGlobalDeploymentSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredGlobalDeploymentSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalDeploymentSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameGlobalDeploymentSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalDeploymentSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeploymentSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalDeploymentSegmentEngine:
    """Runs the global deployment segment steps in order and keeps a trace of each."""

    steps: list[GlobalDeploymentSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalDeploymentSegment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalDeploymentSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_deployment_segment_engine(flags: Registry) -> GlobalDeploymentSegmentEngine:
    return GlobalDeploymentSegmentEngine(
        steps=[GlobalDeploymentSegmentRevisionOffsetAdjuster(weight=0.05), CapGlobalDeploymentSegmentAdjuster(cap=26844.0), TieredGlobalDeploymentSegmentAdjuster(bounds=[421.0, 2571.0, 3674.0, 6766.0], rates=[0.95, 0.92, 1.09, 1.06]), FlaggedGlobalDeploymentSegmentAdjuster(flags=flags, flag="global-deployment-segment-manual", percent=-5.6), NameGlobalDeploymentSegmentAdjuster(factors={"retail": 0.71, "north": 1.08, "central": 1.0}), RoundingGlobalDeploymentSegmentAdjuster(step=0.25)],
        trace=[],
        floor=0.7,
        ceiling=27993.3,
    )


@dataclass
class GlobalDeploymentSegmentView:
    """How screens and exports show a global deployment segment."""

    code: str
    name: str
    title: str
    weight: str
    revision_text: str
    status_label: str


def to_global_deployment_segment_view(item: GlobalDeploymentSegment) -> GlobalDeploymentSegmentView:
    return GlobalDeploymentSegmentView(
        code=item.code,
        name=item.name,
        title=item.title,
        weight=format(item.weight, ".2f"),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_global_deployment_segment_views(items: list[GlobalDeploymentSegment]) -> list[GlobalDeploymentSegmentView]:
    views: list[GlobalDeploymentSegmentView] = []
    for item in items:
        views.append(to_global_deployment_segment_view(item))
    return views


def sum_global_deployment_segment_view(view: GlobalDeploymentSegmentView) -> float:
    parsed_weight = float(view.weight)
    parsed_revision = int(view.revision_text)
    return parsed_weight + float(parsed_revision)


@dataclass
class GlobalDeploymentSegmentReport:
    """Totals of global deployment segments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_global_deployment_segment_report(
    title: str,
    items: list[GlobalDeploymentSegment],
    clock: Clock,
) -> GlobalDeploymentSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalDeploymentSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalDeploymentSegmentDesk:
    """Moves global deployment segments through their life cycle and keeps a journal of what it did."""

    store: GlobalDeploymentSegmentStore
    validator: GlobalDeploymentSegmentValidator
    clock: Clock
    journal: list[str]
    engine: GlobalDeploymentSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDeploymentSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDeploymentSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global deployment segment {code} not found")
        result = self.engine.price(item)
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


def new_global_deployment_segment_desk(
    store: GlobalDeploymentSegmentStore,
    clock: Clock,
    flags: Registry,
) -> GlobalDeploymentSegmentDesk:
    return GlobalDeploymentSegmentDesk(
        store=store,
        validator=default_global_deployment_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_global_deployment_segment_engine(flags),
    )


def global_deployment_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_deployment_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86392.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86392.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_deployment_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
