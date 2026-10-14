"""Tiered dimension cycles: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_exception.query_plan_assignment import query_plan_assignment_bucket
from acme_data.domains.semantic.query_plan.plan_exception.regional_query_plan_estimate import (
    RegionalQueryPlanEstimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredDimensionCycleStatus(StrEnum):
    """Where a tiered dimension cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredDimensionCycle:
    """A tiered dimension cycle. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    tags: list[str]
    attributes: dict[str, str]
    status: TieredDimensionCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDimensionCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredDimensionCycleStatus) -> bool:
        match self.status:
            case TieredDimensionCycleStatus.PLANNED:
                match next_:
                    case TieredDimensionCycleStatus.CANCELLED:
                        return True
                return False
            case TieredDimensionCycleStatus.SCHEDULED:
                match next_:
                    case TieredDimensionCycleStatus.COMPLETED:
                        return True
                return False
            case TieredDimensionCycleStatus.IN_PROGRESS:
                return next_ == TieredDimensionCycleStatus.COMPLETED
            case TieredDimensionCycleStatus.COMPLETED:
                match next_:
                    case TieredDimensionCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDimensionCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered dimension cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered dimension cycle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> TieredDimensionCycle:
        return TieredDimensionCycle(
            code=self.code,
            title=self.title,
            drift=self.drift,
            tags=self.tags,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_dimension_cycle(code: str, title: str) -> TieredDimensionCycle:
    """Starts a tiered dimension cycle in status planned."""
    return TieredDimensionCycle(
        code=code,
        title=title,
        drift=0.0,
        tags=[],
        attributes={},
        status=TieredDimensionCycleStatus.PLANNED,
    )


class TieredDimensionCycleRule(Protocol):
    """A rule a tiered dimension cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredDimensionCycle) -> list[str]: ...


@dataclass
class TieredDimensionCycleTitleLengthRule:
    max_length: int

    def check(self, item: TieredDimensionCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionCycleCodeLengthRule:
    max_length: int

    def check(self, item: TieredDimensionCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredDimensionCycleCodePrefixRule:
    prefix: str

    def check(self, item: TieredDimensionCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredDimensionCycleRequiredCodeRule:
    message: str

    def check(self, item: TieredDimensionCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDimensionCycleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TieredDimensionCycle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TieredDimensionCycleValidator:
    """Runs every rule of a tiered dimension cycle."""

    rules: list[TieredDimensionCycleRule]

    def validate(self, item: TieredDimensionCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDimensionCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDimensionCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_dimension_cycle_validator() -> TieredDimensionCycleValidator:
    return TieredDimensionCycleValidator(
        rules=[TieredDimensionCycleTitleLengthRule(max_length=86400), TieredDimensionCycleCodeLengthRule(max_length=80), TieredDimensionCycleCodePrefixRule(prefix="REF"), TieredDimensionCycleRequiredCodeRule(message="tiered dimension cycle needs this field"), TieredDimensionCycleTagsLimitRule(max_count=3600, banned=[])],
    )


class TieredDimensionCycleStore(Protocol):
    """Keeps tiered dimension cycles by code."""

    def find(self, code: str) -> TieredDimensionCycle | None: ...

    def save(self, item: TieredDimensionCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDimensionCycle]: ...


@dataclass
class MemoryTieredDimensionCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDimensionCycle]
    order: list[str]

    def find(self, code: str) -> TieredDimensionCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDimensionCycle) -> None:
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

    def list(self) -> list[TieredDimensionCycle]:
        out: list[TieredDimensionCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_dimension_cycle_store() -> TieredDimensionCycleStore:
    return MemoryTieredDimensionCycleStore(items={}, order=[])


@dataclass
class CachedTieredDimensionCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDimensionCycleStore
    entries: dict[str, TieredDimensionCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDimensionCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDimensionCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDimensionCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDimensionCycle]:
        return self.inner.list()


def new_cached_tiered_dimension_cycle_store(
    inner: MemoryTieredDimensionCycleStore,
    ttl: int,
    clock: Clock,
) -> TieredDimensionCycleStore:
    return CachedTieredDimensionCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDimensionCycleQuery:
    """Selects tiered dimension cycles. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDimensionCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDimensionCycle]) -> list[TieredDimensionCycle]:
        matched: list[TieredDimensionCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_dimension_cycles(
    store: TieredDimensionCycleStore,
    query: TieredDimensionCycleQuery,
) -> list[TieredDimensionCycle]:
    return query.apply(store.list())


class TieredDimensionCycleAdjuster(Protocol):
    """One step of the tiered dimension cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDimensionCycle, value: float) -> float: ...


@dataclass
class FlaggedTieredDimensionCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredDimensionCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTieredDimensionCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredDimensionCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredDimensionCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredDimensionCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDimensionCycleEngine:
    """Runs the tiered dimension cycle steps in order and keeps a trace of each."""

    steps: list[TieredDimensionCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredDimensionCycle) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TieredDimensionCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_dimension_cycle_engine(flags: Registry) -> TieredDimensionCycleEngine:
    return TieredDimensionCycleEngine(
        steps=[FlaggedTieredDimensionCycleAdjuster(flags=flags, flag="tiered-dimension-cycle-lenient", percent=-7.0), PercentTieredDimensionCycleAdjuster(percent=1.9), MinimumTieredDimensionCycleAdjuster(minimum=49.9)],
        trace=[],
        floor=2.2,
        ceiling=4436.2,
    )


@dataclass
class TieredDimensionCycleView:
    """How screens and exports show a tiered dimension cycle."""

    code: str
    title: str
    drift: str
    status_label: str


def to_tiered_dimension_cycle_view(item: TieredDimensionCycle) -> TieredDimensionCycleView:
    return TieredDimensionCycleView(
        code=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_dimension_cycle_views(items: list[TieredDimensionCycle]) -> list[TieredDimensionCycleView]:
    views: list[TieredDimensionCycleView] = []
    for item in items:
        views.append(to_tiered_dimension_cycle_view(item))
    return views


def sum_tiered_dimension_cycle_view(view: TieredDimensionCycleView) -> float:
    parsed_drift = float(view.drift)
    return parsed_drift


@dataclass
class TieredDimensionCycleReport:
    """Totals of tiered dimension cycles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_dimension_cycle_report(
    title: str,
    items: list[TieredDimensionCycle],
    clock: Clock,
) -> TieredDimensionCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredDimensionCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredDimensionCycleService:
    """Moves tiered dimension cycles through their life cycle and keeps a journal of what it did."""

    store: TieredDimensionCycleStore
    validator: TieredDimensionCycleValidator
    clock: Clock
    journal: list[str]
    engine: TieredDimensionCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dimension cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDimensionCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dimension cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDimensionCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dimension cycle {code} not found")
        result = self.engine.compute(item)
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


def new_tiered_dimension_cycle_service(
    store: TieredDimensionCycleStore,
    clock: Clock,
    flags: Registry,
) -> TieredDimensionCycleService:
    return TieredDimensionCycleService(
        store=store,
        validator=default_tiered_dimension_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_dimension_cycle_engine(flags),
    )


def merge_tiered_dimension_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_dimension_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_tiered_dimension_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-dimension-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_dimension_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_query_plan_estimates_for_cycle(items: list[RegionalQueryPlanEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tiered_dimension_cycles_from_estimate(
    items: list[RegionalQueryPlanEstimate],
) -> list[TieredDimensionCycle]:
    out: list[TieredDimensionCycle] = []
    for item in items:
        derived = new_tiered_dimension_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_tiered_dimension_cycle(item: TieredDimensionCycle) -> str:
    return query_plan_assignment_bucket(item.measured_value())
