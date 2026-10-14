"""Adaptive cursor plans: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.slot.scheduled_cursor_slot import scheduled_cursor_slot_bucket
from acme_data.domains.ingestion.cursor.slot.tiered_cursor_target import TieredCursorTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveCursorPlanStatus(StrEnum):
    """Where a adaptive cursor plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveCursorPlan:
    """A adaptive cursor plan as the cursor team keeps it."""

    code: str
    name: str
    minimum: float
    sequence: int
    rate: float
    status: AdaptiveCursorPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCursorPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCursorPlanStatus) -> bool:
        match self.status:
            case AdaptiveCursorPlanStatus.PLANNED:
                return next_ == AdaptiveCursorPlanStatus.IN_PROGRESS or next_ == AdaptiveCursorPlanStatus.COMPLETED
            case AdaptiveCursorPlanStatus.SCHEDULED:
                match next_:
                    case AdaptiveCursorPlanStatus.COMPLETED:
                        return True
                return False
            case AdaptiveCursorPlanStatus.IN_PROGRESS:
                return next_ == AdaptiveCursorPlanStatus.COMPLETED
            case AdaptiveCursorPlanStatus.COMPLETED:
                return next_ == AdaptiveCursorPlanStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveCursorPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cursor plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_volume(self) -> float:
        return round(self.minimum + self.rate, 2)

    def copy(self) -> AdaptiveCursorPlan:
        return AdaptiveCursorPlan(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            sequence=self.sequence,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_cursor_plan(code: str, name: str) -> AdaptiveCursorPlan:
    """Starts a adaptive cursor plan in status planned."""
    return AdaptiveCursorPlan(
        code=code,
        name=name,
        minimum=0.0,
        sequence=0,
        rate=0.0,
        status=AdaptiveCursorPlanStatus.PLANNED,
    )


class AdaptiveCursorPlanRule(Protocol):
    """A rule a adaptive cursor plan must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCursorPlan) -> list[str]: ...


@dataclass
class AdaptiveCursorPlanCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveCursorPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveCursorPlanRequiredNameRule:
    message: str

    def check(self, item: AdaptiveCursorPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCursorPlanSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCursorPlan) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCursorPlanRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCursorPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCursorPlanMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCursorPlan) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCursorPlanValidator:
    """Runs every rule of a adaptive cursor plan."""

    rules: list[AdaptiveCursorPlanRule]

    def validate(self, item: AdaptiveCursorPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCursorPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCursorPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cursor_plan_validator() -> AdaptiveCursorPlanValidator:
    return AdaptiveCursorPlanValidator(
        rules=[AdaptiveCursorPlanCodePrefixRule(prefix="Q"), AdaptiveCursorPlanRequiredNameRule(message="adaptive cursor plan needs an entry"), AdaptiveCursorPlanSequenceRangeRule(min=80, max=3600), AdaptiveCursorPlanRequiredCodeRule(message="adaptive cursor plan needs a value"), AdaptiveCursorPlanMinimumRangeRule(min=9.6, max=973.7)],
    )


class AdaptiveCursorPlanStore(Protocol):
    """Keeps adaptive cursor plans by code."""

    def find(self, code: str) -> AdaptiveCursorPlan | None: ...

    def save(self, item: AdaptiveCursorPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCursorPlan]: ...


@dataclass
class MemoryAdaptiveCursorPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCursorPlan]
    order: list[str]

    def find(self, code: str) -> AdaptiveCursorPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCursorPlan) -> None:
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

    def list(self) -> list[AdaptiveCursorPlan]:
        out: list[AdaptiveCursorPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_cursor_plan_store() -> AdaptiveCursorPlanStore:
    return MemoryAdaptiveCursorPlanStore(items={}, order=[])


@dataclass
class CachedAdaptiveCursorPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCursorPlanStore
    entries: dict[str, AdaptiveCursorPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCursorPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCursorPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCursorPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCursorPlan]:
        return self.inner.list()


def new_cached_adaptive_cursor_plan_store(
    inner: MemoryAdaptiveCursorPlanStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCursorPlanStore:
    return CachedAdaptiveCursorPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCursorPlanQuery:
    """Selects adaptive cursor plans. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCursorPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCursorPlan]) -> list[AdaptiveCursorPlan]:
        matched: list[AdaptiveCursorPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_cursor_plans(
    store: AdaptiveCursorPlanStore,
    query: AdaptiveCursorPlanQuery,
) -> list[AdaptiveCursorPlan]:
    return query.apply(store.list())


class AdaptiveCursorPlanModifier(Protocol):
    """One step of the adaptive cursor plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCursorPlan, value: float) -> float: ...


@dataclass
class MinimumAdaptiveCursorPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCursorPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveCursorPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveCursorPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveCursorPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCursorPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveCursorPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCursorPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveCursorPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveCursorPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveCursorPlanEngine:
    """Runs the adaptive cursor plan steps in order and keeps a trace of each."""

    steps: list[AdaptiveCursorPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveCursorPlan) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCursorPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_cursor_plan_engine(flags: Registry) -> AdaptiveCursorPlanEngine:
    return AdaptiveCursorPlanEngine(
        steps=[MinimumAdaptiveCursorPlanAdjuster(minimum=8.9), PercentAdaptiveCursorPlanAdjuster(percent=19.2), CapAdaptiveCursorPlanAdjuster(cap=33987.0), RoundingAdaptiveCursorPlanAdjuster(step=0.05), FlaggedAdaptiveCursorPlanAdjuster(flags=flags, flag="adaptive-cursor-plan-legacy", percent=-9.3)],
        trace=[],
        floor=3.8,
        ceiling=86860.1,
    )


@dataclass
class AdaptiveCursorPlanReport:
    """Totals of adaptive cursor plans by name."""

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


def build_adaptive_cursor_plan_report(
    title: str,
    items: list[AdaptiveCursorPlan],
    clock: Clock,
) -> AdaptiveCursorPlanReport:
    groups: dict[str, list[AdaptiveCursorPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveCursorPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveCursorPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveCursorPlanWorkflow:
    """Moves adaptive cursor plans through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCursorPlanStore
    validator: AdaptiveCursorPlanValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCursorPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cursor plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCursorPlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cursor plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCursorPlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cursor plan {code} not found")
        result = self.engine.compute(item)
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


def new_adaptive_cursor_plan_workflow(
    store: AdaptiveCursorPlanStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveCursorPlanWorkflow:
    return AdaptiveCursorPlanWorkflow(
        store=store,
        validator=default_adaptive_cursor_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_cursor_plan_engine(flags),
    )


def probe_adaptive_cursor_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-cursor-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_cursor_plan(score: float) -> str:
    """Names the band a adaptive cursor plan score falls in."""
    if score < 39.1:
        return "high"
    if score < 57.1:
        return "medium"
    if score < 75.9:
        return "ok"
    return "low"


def merge_adaptive_cursor_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_cursor_targets_for_plan(items: list[TieredCursorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_adaptive_cursor_plans_from_target(items: list[TieredCursorTarget]) -> list[AdaptiveCursorPlan]:
    out: list[AdaptiveCursorPlan] = []
    for item in items:
        derived = new_adaptive_cursor_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_adaptive_cursor_plan(item: AdaptiveCursorPlan) -> str:
    return scheduled_cursor_slot_bucket(item.weighted_volume())
