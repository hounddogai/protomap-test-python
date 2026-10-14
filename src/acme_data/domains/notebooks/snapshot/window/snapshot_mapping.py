"""Snapshot mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotMappingStatus(StrEnum):
    """Where a snapshot mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SnapshotMapping:
    """One snapshot mapping, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    region: str
    sequence: int
    pinned: bool
    budget: float
    ratio: float
    revision: int
    margin: float
    status: SnapshotMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SnapshotMappingStatus) -> bool:
        match self.status:
            case SnapshotMappingStatus.IDLE:
                return next_ == SnapshotMappingStatus.STOPPED
            case SnapshotMappingStatus.WARMING:
                return next_ == SnapshotMappingStatus.DRAINING
            case SnapshotMappingStatus.READY:
                return next_ == SnapshotMappingStatus.STOPPED
            case SnapshotMappingStatus.DRAINING:
                match next_:
                    case SnapshotMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) - float(self.sequence), 2)

    def copy(self) -> SnapshotMapping:
        return SnapshotMapping(
            code=self.code,
            title=self.title,
            phone=self.phone,
            region=self.region,
            sequence=self.sequence,
            pinned=self.pinned,
            budget=self.budget,
            ratio=self.ratio,
            revision=self.revision,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_snapshot_mapping(code: str, title: str) -> SnapshotMapping:
    """Starts a snapshot mapping in status idle."""
    return SnapshotMapping(
        code=code,
        title=title,
        phone="",
        region="",
        sequence=0,
        pinned=False,
        budget=0.0,
        ratio=0.0,
        revision=0,
        margin=0.0,
        status=SnapshotMappingStatus.IDLE,
    )


class SnapshotMappingRule(Protocol):
    """A rule a snapshot mapping must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotMapping) -> list[str]: ...


@dataclass
class SnapshotMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SnapshotMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class SnapshotMappingBudgetRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotMapping) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotMappingRequiredTitleRule:
    message: str

    def check(self, item: SnapshotMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotMappingValidator:
    """Runs every rule of a snapshot mapping."""

    rules: list[SnapshotMappingRule]

    def validate(self, item: SnapshotMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_mapping_validator() -> SnapshotMappingValidator:
    return SnapshotMappingValidator(
        rules=[SnapshotMappingAllowedCodeRule(allowed=[]), SnapshotMappingBudgetRangeRule(min=9.8, max=3215.7), SnapshotMappingRequiredTitleRule(message="snapshot mapping needs this field")],
    )


class SnapshotMappingStore(Protocol):
    """Keeps snapshot mappings by code."""

    def find(self, code: str) -> SnapshotMapping | None: ...

    def save(self, item: SnapshotMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotMapping]: ...


@dataclass
class MemorySnapshotMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotMapping]
    order: list[str]

    def find(self, code: str) -> SnapshotMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotMapping) -> None:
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

    def list(self) -> list[SnapshotMapping]:
        out: list[SnapshotMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_mapping_store() -> SnapshotMappingStore:
    return MemorySnapshotMappingStore(items={}, order=[])


@dataclass
class CachedSnapshotMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotMappingStore
    entries: dict[str, SnapshotMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotMapping]:
        return self.inner.list()


def new_cached_snapshot_mapping_store(
    inner: MemorySnapshotMappingStore,
    ttl: int,
    clock: Clock,
) -> SnapshotMappingStore:
    return CachedSnapshotMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotMappingQuery:
    """Selects snapshot mappings. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotMapping) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotMapping]) -> list[SnapshotMapping]:
        matched: list[SnapshotMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_mappings(store: SnapshotMappingStore, query: SnapshotMappingQuery) -> list[SnapshotMapping]:
    return query.apply(store.list())


class SnapshotMappingStep(Protocol):
    """One step of the snapshot mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotMapping, value: float) -> float: ...


@dataclass
class PercentSnapshotMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSnapshotMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSnapshotMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSnapshotMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionSnapshotMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SnapshotMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotMappingEngine:
    """Runs the snapshot mapping steps in order and keeps a trace of each."""

    steps: list[SnapshotMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotMapping) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_mapping_engine() -> SnapshotMappingEngine:
    return SnapshotMappingEngine(
        steps=[PercentSnapshotMappingAdjuster(percent=9.8), MinimumSnapshotMappingAdjuster(minimum=20.7), CapSnapshotMappingAdjuster(cap=28379.0), TieredSnapshotMappingAdjuster(bounds=[411.0, 4650.0, 5718.0, 6748.0], rates=[1.11, 0.92, 1.0, 0.91]), RegionSnapshotMappingAdjuster(factors={"west": 1.33, "retail": 0.74})],
        trace=[],
        floor=1.1,
        ceiling=79251.1,
    )


@dataclass
class SnapshotMappingView:
    """How screens and exports show a snapshot mapping."""

    code: str
    title: str
    phone: str
    region: str
    sequence_text: str
    pinned: str
    budget_text: str
    ratio: str
    revision: str
    margin: str
    status_label: str


def to_snapshot_mapping_view(item: SnapshotMapping) -> SnapshotMappingView:
    return SnapshotMappingView(
        code=truncate(item.code, 120),
        title=item.title,
        phone=item.phone,
        region=item.region,
        sequence_text=str(item.sequence),
        pinned=f"{item.pinned}",
        budget_text=format(item.budget, ".2f"),
        ratio=format(item.ratio, ".2f"),
        revision=str(item.revision),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_mapping_views(items: list[SnapshotMapping]) -> list[SnapshotMappingView]:
    views: list[SnapshotMappingView] = []
    for item in items:
        views.append(to_snapshot_mapping_view(item))
    return views


def sum_snapshot_mapping_view(view: SnapshotMappingView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_budget = float(view.budget_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_sequence) + parsed_budget + parsed_ratio


@dataclass
class SnapshotMappingReport:
    """Totals of snapshot mappings by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_snapshot_mapping_report(title: str, items: list[SnapshotMapping], clock: Clock) -> SnapshotMappingReport:
    groups: dict[str, list[SnapshotMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SnapshotMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotMappingWorkflow:
    """Moves snapshot mappings through their life cycle and keeps a journal of what it did."""

    store: SnapshotMappingStore
    validator: SnapshotMappingValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_snapshot_mapping_workflow(store: SnapshotMappingStore, clock: Clock) -> SnapshotMappingWorkflow:
    return SnapshotMappingWorkflow(
        store=store,
        validator=default_snapshot_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_mapping_engine(),
    )


def normalize_snapshot_mapping_code(code: str) -> str:
    """Puts a snapshot mapping code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"


def snapshot_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_snapshot_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
