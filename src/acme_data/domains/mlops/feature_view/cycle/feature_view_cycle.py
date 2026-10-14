"""Feature view cycles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewCycleStatus(StrEnum):
    """Where a feature view cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewCycle:
    """A feature view cycle as the feature view team keeps it."""

    code: str
    name: str
    notes: str
    created_at: int
    drift: float
    status: FeatureViewCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewCycleStatus) -> bool:
        match self.status:
            case FeatureViewCycleStatus.REQUESTED:
                match next_:
                    case FeatureViewCycleStatus.GRANTED | FeatureViewCycleStatus.EXPIRED:
                        return True
                return False
            case FeatureViewCycleStatus.GRANTED:
                match next_:
                    case FeatureViewCycleStatus.EXPIRED:
                        return True
                return False
            case FeatureViewCycleStatus.REVOKED:
                match next_:
                    case FeatureViewCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(self.drift - float(self.created_at), 2)

    def copy(self) -> FeatureViewCycle:
        return FeatureViewCycle(
            code=self.code,
            name=self.name,
            notes=self.notes,
            created_at=self.created_at,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_cycle(code: str, name: str) -> FeatureViewCycle:
    """Starts a feature view cycle in status requested."""
    return FeatureViewCycle(
        code=code,
        name=name,
        notes="",
        created_at=0,
        drift=0.0,
        status=FeatureViewCycleStatus.REQUESTED,
    )


class FeatureViewCycleRule(Protocol):
    """A rule a feature view cycle must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewCycle) -> list[str]: ...


@dataclass
class FeatureViewCycleRequiredNotesRule:
    message: str

    def check(self, item: FeatureViewCycle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FeatureViewCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class FeatureViewCycleRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewCycleValidator:
    """Runs every rule of a feature view cycle."""

    rules: list[FeatureViewCycleRule]

    def validate(self, item: FeatureViewCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_cycle_validator() -> FeatureViewCycleValidator:
    return FeatureViewCycleValidator(
        rules=[FeatureViewCycleRequiredNotesRule(message="feature view cycle needs this field"), FeatureViewCycleAllowedCodeRule(allowed=["rolling", "fallback", "primary"]), FeatureViewCycleRequiredCodeRule(message="feature view cycle needs a value")],
    )


class FeatureViewCycleStore(Protocol):
    """Keeps feature view cycles by code."""

    def find(self, code: str) -> FeatureViewCycle | None: ...

    def save(self, item: FeatureViewCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewCycle]: ...


@dataclass
class MemoryFeatureViewCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewCycle]
    order: list[str]

    def find(self, code: str) -> FeatureViewCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewCycle) -> None:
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

    def list(self) -> list[FeatureViewCycle]:
        out: list[FeatureViewCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_cycle_store() -> FeatureViewCycleStore:
    return MemoryFeatureViewCycleStore(items={}, order=[])


@dataclass
class CachedFeatureViewCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewCycleStore
    entries: dict[str, FeatureViewCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewCycle]:
        return self.inner.list()


def new_cached_feature_view_cycle_store(
    inner: MemoryFeatureViewCycleStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewCycleStore:
    return CachedFeatureViewCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewCycleQuery:
    """Selects feature view cycles. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewCycle]) -> list[FeatureViewCycle]:
        matched: list[FeatureViewCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_cycles(store: FeatureViewCycleStore, query: FeatureViewCycleQuery) -> list[FeatureViewCycle]:
    return query.apply(store.list())


class FeatureViewCycleAdjuster(Protocol):
    """One step of the feature view cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewCycle, value: float) -> float: ...


@dataclass
class PercentFeatureViewCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFeatureViewCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewCycleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: FeatureViewCycle, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class NameFeatureViewCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FeatureViewCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFeatureViewCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFeatureViewCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FeatureViewCycleEngine:
    """Runs the feature view cycle steps in order and keeps a trace of each."""

    steps: list[FeatureViewCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewCycle) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[FeatureViewCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_cycle_engine(flags: Registry) -> FeatureViewCycleEngine:
    return FeatureViewCycleEngine(
        steps=[PercentFeatureViewCycleAdjuster(percent=-13.3), FlaggedFeatureViewCycleAdjuster(flags=flags, flag="feature-view-cycle-default", percent=9.9), FeatureViewCycleDriftOffsetAdjuster(weight=0.43), NameFeatureViewCycleAdjuster(factors={"south": 1.32}), RoundingFeatureViewCycleAdjuster(step=0.5), MinimumFeatureViewCycleAdjuster(minimum=25.0)],
        trace=[],
        floor=4.5,
        ceiling=32979.8,
    )


@dataclass
class FeatureViewCycleView:
    """How screens and exports show a feature view cycle."""

    code: str
    name: str
    notes_text: str
    created_at_text: str
    drift: str
    status_label: str


def to_feature_view_cycle_view(item: FeatureViewCycle) -> FeatureViewCycleView:
    return FeatureViewCycleView(
        code=item.code,
        name=item.name,
        notes_text=item.notes,
        created_at_text=str(item.created_at),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_cycle_views(items: list[FeatureViewCycle]) -> list[FeatureViewCycleView]:
    views: list[FeatureViewCycleView] = []
    for item in items:
        views.append(to_feature_view_cycle_view(item))
    return views


def sum_feature_view_cycle_view(view: FeatureViewCycleView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_drift = float(view.drift)
    return float(parsed_created_at) + parsed_drift


@dataclass
class FeatureViewCycleReport:
    """Totals of feature view cycles by name."""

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


def build_feature_view_cycle_report(
    title: str,
    items: list[FeatureViewCycle],
    clock: Clock,
) -> FeatureViewCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_feature_view_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_feature_view_cycle_code(code: str) -> str:
    """Puts a feature view cycle code in its canonical FVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVC-"):
        return clean
    return f"FVC-{clean.replace(' ', '-')}"


def feature_view_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def feature_view_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
