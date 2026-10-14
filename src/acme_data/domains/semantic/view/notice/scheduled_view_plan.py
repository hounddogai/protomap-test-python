"""Scheduled view plans: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledViewPlanStatus(StrEnum):
    """Where a scheduled view plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledViewPlan:
    """One scheduled view plan, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    summary: str
    cost: float
    updated_at: int
    status: ScheduledViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledViewPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledViewPlanStatus) -> bool:
        match self.status:
            case ScheduledViewPlanStatus.PROPOSED:
                return next_ == ScheduledViewPlanStatus.APPROVED
            case ScheduledViewPlanStatus.APPROVED:
                match next_:
                    case ScheduledViewPlanStatus.REJECTED | ScheduledViewPlanStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledViewPlanStatus.REJECTED:
                match next_:
                    case ScheduledViewPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.cost + float(self.updated_at), 2)

    def copy(self) -> ScheduledViewPlan:
        return ScheduledViewPlan(
            code=self.code,
            name=self.name,
            partition=self.partition,
            summary=self.summary,
            cost=self.cost,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_view_plan(code: str, name: str) -> ScheduledViewPlan:
    """Starts a scheduled view plan in status proposed."""
    return ScheduledViewPlan(
        code=code,
        name=name,
        partition="",
        summary="",
        cost=0.0,
        updated_at=0,
        status=ScheduledViewPlanStatus.PROPOSED,
    )


class ScheduledViewPlanRule(Protocol):
    """A rule a scheduled view plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledViewPlan) -> list[str]: ...


@dataclass
class ScheduledViewPlanCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledViewPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledViewPlanRequiredSummaryRule:
    message: str

    def check(self, item: ScheduledViewPlan) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledViewPlanRequiredNameRule:
    message: str

    def check(self, item: ScheduledViewPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledViewPlanCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledViewPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledViewPlanPartitionLengthRule:
    max_length: int

    def check(self, item: ScheduledViewPlan) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledViewPlanCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledViewPlan) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledViewPlanValidator:
    """Runs every rule of a scheduled view plan."""

    rules: list[ScheduledViewPlanRule]

    def validate(self, item: ScheduledViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_view_plan_validator() -> ScheduledViewPlanValidator:
    return ScheduledViewPlanValidator(
        rules=[ScheduledViewPlanCodePrefixRule(prefix="Q"), ScheduledViewPlanRequiredSummaryRule(message="scheduled view plan needs an entry"), ScheduledViewPlanRequiredNameRule(message="scheduled view plan needs a value"), ScheduledViewPlanCodeLengthRule(max_length=3600), ScheduledViewPlanPartitionLengthRule(max_length=64), ScheduledViewPlanCostRangeRule(min=7.7, max=3617.1)],
    )


class ScheduledViewPlanStore(Protocol):
    """Keeps scheduled view plans by code."""

    def find(self, code: str) -> ScheduledViewPlan | None: ...

    def save(self, item: ScheduledViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledViewPlan]: ...


@dataclass
class MemoryScheduledViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledViewPlan]
    order: list[str]

    def find(self, code: str) -> ScheduledViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledViewPlan) -> None:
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

    def list(self) -> list[ScheduledViewPlan]:
        out: list[ScheduledViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_view_plan_store() -> ScheduledViewPlanStore:
    return MemoryScheduledViewPlanStore(items={}, order=[])


@dataclass
class CachedScheduledViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledViewPlanStore
    entries: dict[str, ScheduledViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledViewPlan]:
        return self.inner.list()


def new_cached_scheduled_view_plan_store(
    inner: MemoryScheduledViewPlanStore,
    ttl: int,
    clock: Clock,
) -> ScheduledViewPlanStore:
    return CachedScheduledViewPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduledViewPlanQuery:
    """Selects scheduled view plans. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledViewPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledViewPlan]) -> list[ScheduledViewPlan]:
        matched: list[ScheduledViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_view_plans(
    store: ScheduledViewPlanStore,
    query: ScheduledViewPlanQuery,
) -> list[ScheduledViewPlan]:
    return query.apply(store.list())


class ScheduledViewPlanFactor(Protocol):
    """One step of the scheduled view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledViewPlan, value: float) -> float: ...


@dataclass
class NameScheduledViewPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledViewPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledViewPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledViewPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledViewPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledViewPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledViewPlanEngine:
    """Runs the scheduled view plan steps in order and keeps a trace of each."""

    steps: list[ScheduledViewPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledViewPlan) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ScheduledViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_view_plan_engine(flags: Registry) -> ScheduledViewPlanEngine:
    return ScheduledViewPlanEngine(
        steps=[NameScheduledViewPlanAdjuster(factors={"south": 1.01, "east": 1.19}), PercentScheduledViewPlanAdjuster(percent=16.0), FlaggedScheduledViewPlanAdjuster(flags=flags, flag="scheduled-view-plan-legacy", percent=-7.1), TieredScheduledViewPlanAdjuster(bounds=[5282.0, 5471.0, 5725.0, 8726.0], rates=[1.07, 0.86, 0.91, 1.17])],
        trace=[],
        floor=3.5,
        ceiling=66509.7,
    )


@dataclass
class ScheduledViewPlanReport:
    """Totals of scheduled view plans by name."""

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


def build_scheduled_view_plan_report(
    title: str,
    items: list[ScheduledViewPlan],
    clock: Clock,
) -> ScheduledViewPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledViewPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledViewPlanManager:
    """Moves scheduled view plans through their life cycle and keeps a journal of what it did."""

    store: ScheduledViewPlanStore
    validator: ScheduledViewPlanValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledViewPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled view plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledViewPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled view plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledViewPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled view plan {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_view_plan_manager(
    store: ScheduledViewPlanStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledViewPlanManager:
    return ScheduledViewPlanManager(
        store=store,
        validator=default_scheduled_view_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_view_plan_engine(flags),
    )


def merge_scheduled_view_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_view_plan_code(code: str) -> str:
    """Puts a scheduled view plan code in its canonical SVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVP-"):
        return clean
    return f"SVP-{clean.replace(' ', '-')}"


def probe_scheduled_view_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-view-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
