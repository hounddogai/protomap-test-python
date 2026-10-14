"""Weighted snapshot milestones: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedSnapshotMilestoneStatus(StrEnum):
    """Where a weighted snapshot milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedSnapshotMilestone:
    """One weighted snapshot milestone, with what the planners need to act on it."""

    code: str
    title: str
    timezone: str
    source: str
    column: str
    attributes: dict[str, str]
    quantity: int
    watermark: int
    status: WeightedSnapshotMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedSnapshotMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedSnapshotMilestoneStatus) -> bool:
        match self.status:
            case WeightedSnapshotMilestoneStatus.IDLE:
                return next_ == WeightedSnapshotMilestoneStatus.WARMING
            case WeightedSnapshotMilestoneStatus.WARMING:
                return next_ == WeightedSnapshotMilestoneStatus.READY or next_ == WeightedSnapshotMilestoneStatus.DRAINING
            case WeightedSnapshotMilestoneStatus.READY:
                match next_:
                    case WeightedSnapshotMilestoneStatus.DRAINING:
                        return True
                return False
            case WeightedSnapshotMilestoneStatus.DRAINING:
                match next_:
                    case WeightedSnapshotMilestoneStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedSnapshotMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted snapshot milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted snapshot milestone'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.quantity) * float(self.watermark), 2)

    def copy(self) -> WeightedSnapshotMilestone:
        return WeightedSnapshotMilestone(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            source=self.source,
            column=self.column,
            attributes=self.attributes,
            quantity=self.quantity,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_snapshot_milestone(code: str, title: str) -> WeightedSnapshotMilestone:
    """Starts a weighted snapshot milestone in status idle."""
    return WeightedSnapshotMilestone(
        code=code,
        title=title,
        timezone="",
        source="",
        column="",
        attributes={},
        quantity=0,
        watermark=0,
        status=WeightedSnapshotMilestoneStatus.IDLE,
    )


class WeightedSnapshotMilestoneRule(Protocol):
    """A rule a weighted snapshot milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedSnapshotMilestone) -> list[str]: ...


@dataclass
class WeightedSnapshotMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: WeightedSnapshotMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSnapshotMilestoneAllowedSourceRule:
    allowed: list[str]

    def check(self, item: WeightedSnapshotMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class WeightedSnapshotMilestoneTimezoneLengthRule:
    max_length: int

    def check(self, item: WeightedSnapshotMilestone) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSnapshotMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: WeightedSnapshotMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedSnapshotMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: WeightedSnapshotMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedSnapshotMilestoneRequiredTitleRule:
    message: str

    def check(self, item: WeightedSnapshotMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedSnapshotMilestoneValidator:
    """Runs every rule of a weighted snapshot milestone."""

    rules: list[WeightedSnapshotMilestoneRule]

    def validate(self, item: WeightedSnapshotMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedSnapshotMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedSnapshotMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_snapshot_milestone_validator() -> WeightedSnapshotMilestoneValidator:
    return WeightedSnapshotMilestoneValidator(
        rules=[WeightedSnapshotMilestoneTitleLengthRule(max_length=1000), WeightedSnapshotMilestoneAllowedSourceRule(allowed=["capped"]), WeightedSnapshotMilestoneTimezoneLengthRule(max_length=86400), WeightedSnapshotMilestoneCodePrefixRule(prefix="X"), WeightedSnapshotMilestoneCodeLengthRule(max_length=255), WeightedSnapshotMilestoneRequiredTitleRule(message="weighted snapshot milestone needs an entry")],
    )


class WeightedSnapshotMilestoneStore(Protocol):
    """Keeps weighted snapshot milestones by code."""

    def find(self, code: str) -> WeightedSnapshotMilestone | None: ...

    def save(self, item: WeightedSnapshotMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedSnapshotMilestone]: ...


@dataclass
class MemoryWeightedSnapshotMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedSnapshotMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedSnapshotMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedSnapshotMilestone) -> None:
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

    def list(self) -> list[WeightedSnapshotMilestone]:
        out: list[WeightedSnapshotMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_snapshot_milestone_store() -> WeightedSnapshotMilestoneStore:
    return MemoryWeightedSnapshotMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedSnapshotMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedSnapshotMilestoneStore
    entries: dict[str, WeightedSnapshotMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedSnapshotMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedSnapshotMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedSnapshotMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedSnapshotMilestone]:
        return self.inner.list()


def new_cached_weighted_snapshot_milestone_store(
    inner: MemoryWeightedSnapshotMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedSnapshotMilestoneStore:
    return CachedWeightedSnapshotMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedSnapshotMilestoneQuery:
    """Selects weighted snapshot milestones. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedSnapshotMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedSnapshotMilestone]) -> list[WeightedSnapshotMilestone]:
        matched: list[WeightedSnapshotMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_snapshot_milestones(
    store: WeightedSnapshotMilestoneStore,
    query: WeightedSnapshotMilestoneQuery,
) -> list[WeightedSnapshotMilestone]:
    return query.apply(store.list())


class WeightedSnapshotMilestoneStep(Protocol):
    """One step of the weighted snapshot milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float: ...


@dataclass
class CapWeightedSnapshotMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedSnapshotMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedSnapshotMilestoneWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class SourceWeightedSnapshotMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWeightedSnapshotMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedSnapshotMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedSnapshotMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedSnapshotMilestoneEngine:
    """Runs the weighted snapshot milestone steps in order and keeps a trace of each."""

    steps: list[WeightedSnapshotMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedSnapshotMilestone) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedSnapshotMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_snapshot_milestone_engine(flags: Registry) -> WeightedSnapshotMilestoneEngine:
    return WeightedSnapshotMilestoneEngine(
        steps=[CapWeightedSnapshotMilestoneAdjuster(cap=22198.0), RoundingWeightedSnapshotMilestoneAdjuster(step=0.25), WeightedSnapshotMilestoneWatermarkOffsetAdjuster(weight=1.6), SourceWeightedSnapshotMilestoneAdjuster(factors={"south": 0.85, "retail": 1.3}), TieredWeightedSnapshotMilestoneAdjuster(bounds=[1853.0, 4025.0, 7985.0], rates=[0.82, 1.04, 1.11]), FlaggedWeightedSnapshotMilestoneAdjuster(flags=flags, flag="weighted-snapshot-milestone-batched", percent=7.2)],
        trace=[],
        floor=4.0,
        ceiling=92733.6,
    )


@dataclass
class WeightedSnapshotMilestoneView:
    """How screens and exports show a weighted snapshot milestone."""

    code: str
    title_text: str
    timezone: str
    source_text: str
    column: str
    quantity: str
    watermark: str
    status_label: str


def to_weighted_snapshot_milestone_view(item: WeightedSnapshotMilestone) -> WeightedSnapshotMilestoneView:
    return WeightedSnapshotMilestoneView(
        code=item.code,
        title_text=item.title,
        timezone=item.timezone,
        source_text=truncate(item.source, 40),
        column=item.column,
        quantity=str(item.quantity),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_snapshot_milestone_views(
    items: list[WeightedSnapshotMilestone],
) -> list[WeightedSnapshotMilestoneView]:
    views: list[WeightedSnapshotMilestoneView] = []
    for item in items:
        views.append(to_weighted_snapshot_milestone_view(item))
    return views


def sum_weighted_snapshot_milestone_view(view: WeightedSnapshotMilestoneView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_watermark = int(view.watermark)
    return float(parsed_quantity) + float(parsed_watermark)


@dataclass
class WeightedSnapshotMilestoneWorkflow:
    """Moves weighted snapshot milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedSnapshotMilestoneStore
    validator: WeightedSnapshotMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: WeightedSnapshotMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted snapshot milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedSnapshotMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted snapshot milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedSnapshotMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted snapshot milestone {code} not found")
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


def new_weighted_snapshot_milestone_workflow(
    store: WeightedSnapshotMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> WeightedSnapshotMilestoneWorkflow:
    return WeightedSnapshotMilestoneWorkflow(
        store=store,
        validator=default_weighted_snapshot_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_snapshot_milestone_engine(flags),
    )


def normalize_weighted_snapshot_milestone_code(code: str) -> str:
    """Puts a weighted snapshot milestone code in its canonical WSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WSM-"):
        return clean
    return f"WSM-{clean.replace(' ', '-')}"


def weighted_snapshot_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
