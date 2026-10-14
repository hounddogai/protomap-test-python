"""Global sync run cycles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalSyncRunCycleStatus(StrEnum):
    """Where a global sync run cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalSyncRunCycle:
    """A global sync run cycle. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    drift: float
    summary: str
    partition: str
    pinned: bool
    rate: float
    job_id: str
    floor_value: float
    budget: float
    status: GlobalSyncRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSyncRunCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalSyncRunCycleStatus) -> bool:
        match self.status:
            case GlobalSyncRunCycleStatus.OPEN:
                match next_:
                    case GlobalSyncRunCycleStatus.REOPENED | GlobalSyncRunCycleStatus.ARCHIVED:
                        return True
                return False
            case GlobalSyncRunCycleStatus.IN_REVIEW:
                return next_ == GlobalSyncRunCycleStatus.REOPENED or next_ == GlobalSyncRunCycleStatus.ARCHIVED
            case GlobalSyncRunCycleStatus.RESOLVED:
                match next_:
                    case GlobalSyncRunCycleStatus.REOPENED:
                        return True
                return False
            case GlobalSyncRunCycleStatus.REOPENED:
                return next_ == GlobalSyncRunCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalSyncRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global sync run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(self.drift * self.floor_value, 2)

    def copy(self) -> GlobalSyncRunCycle:
        return GlobalSyncRunCycle(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            drift=self.drift,
            summary=self.summary,
            partition=self.partition,
            pinned=self.pinned,
            rate=self.rate,
            job_id=self.job_id,
            floor_value=self.floor_value,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_sync_run_cycle(code: str, label: str) -> GlobalSyncRunCycle:
    """Starts a global sync run cycle in status open."""
    return GlobalSyncRunCycle(
        code=code,
        label=label,
        sample_rate=0.0,
        drift=0.0,
        summary="",
        partition="",
        pinned=False,
        rate=0.0,
        job_id="",
        floor_value=0.0,
        budget=0.0,
        status=GlobalSyncRunCycleStatus.OPEN,
    )


class GlobalSyncRunCycleRule(Protocol):
    """A rule a global sync run cycle must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSyncRunCycle) -> list[str]: ...


@dataclass
class GlobalSyncRunCycleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSyncRunCycle) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class GlobalSyncRunCycleAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: GlobalSyncRunCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is out of range"]
        return []


@dataclass
class GlobalSyncRunCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSyncRunCycle) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalSyncRunCycleLabelLengthRule:
    max_length: int

    def check(self, item: GlobalSyncRunCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSyncRunCycleRequiredSummaryRule:
    message: str

    def check(self, item: GlobalSyncRunCycle) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSyncRunCycleDriftRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSyncRunCycle) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalSyncRunCycleValidator:
    """Runs every rule of a global sync run cycle."""

    rules: list[GlobalSyncRunCycleRule]

    def validate(self, item: GlobalSyncRunCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalSyncRunCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSyncRunCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_sync_run_cycle_validator() -> GlobalSyncRunCycleValidator:
    return GlobalSyncRunCycleValidator(
        rules=[GlobalSyncRunCycleFloorValueRangeRule(min=6.4, max=1678.5), GlobalSyncRunCycleAllowedSummaryRule(allowed=["regional"]), GlobalSyncRunCycleRateRangeRule(min=5.2, max=3445.4), GlobalSyncRunCycleLabelLengthRule(max_length=1000), GlobalSyncRunCycleRequiredSummaryRule(message="global sync run cycle needs this field"), GlobalSyncRunCycleDriftRangeRule(min=4.1, max=1962.8)],
    )


class GlobalSyncRunCycleStore(Protocol):
    """Keeps global sync run cycles by code."""

    def find(self, code: str) -> GlobalSyncRunCycle | None: ...

    def save(self, item: GlobalSyncRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSyncRunCycle]: ...


@dataclass
class MemoryGlobalSyncRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSyncRunCycle]
    order: list[str]

    def find(self, code: str) -> GlobalSyncRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSyncRunCycle) -> None:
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

    def list(self) -> list[GlobalSyncRunCycle]:
        out: list[GlobalSyncRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_sync_run_cycle_store() -> GlobalSyncRunCycleStore:
    return MemoryGlobalSyncRunCycleStore(items={}, order=[])


@dataclass
class CachedGlobalSyncRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSyncRunCycleStore
    entries: dict[str, GlobalSyncRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSyncRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSyncRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSyncRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSyncRunCycle]:
        return self.inner.list()


def new_cached_global_sync_run_cycle_store(
    inner: MemoryGlobalSyncRunCycleStore,
    ttl: int,
    clock: Clock,
) -> GlobalSyncRunCycleStore:
    return CachedGlobalSyncRunCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalSyncRunCycleQuery:
    """Selects global sync run cycles. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSyncRunCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSyncRunCycle]) -> list[GlobalSyncRunCycle]:
        matched: list[GlobalSyncRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_sync_run_cycles(
    store: GlobalSyncRunCycleStore,
    query: GlobalSyncRunCycleQuery,
) -> list[GlobalSyncRunCycle]:
    return query.apply(store.list())


class GlobalSyncRunCycleAdjuster(Protocol):
    """One step of the global sync run cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSyncRunCycle, value: float) -> float: ...


@dataclass
class TieredGlobalSyncRunCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalSyncRunCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalSyncRunCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalSyncRunCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalSyncRunCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalSyncRunCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalSyncRunCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalSyncRunCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelGlobalSyncRunCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalSyncRunCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalSyncRunCycleEngine:
    """Runs the global sync run cycle steps in order and keeps a trace of each."""

    steps: list[GlobalSyncRunCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalSyncRunCycle) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[GlobalSyncRunCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_sync_run_cycle_engine() -> GlobalSyncRunCycleEngine:
    return GlobalSyncRunCycleEngine(
        steps=[TieredGlobalSyncRunCycleAdjuster(bounds=[947.0, 1738.0], rates=[1.18, 1.14]), RoundingGlobalSyncRunCycleAdjuster(step=0.05), MinimumGlobalSyncRunCycleAdjuster(minimum=7.6), CapGlobalSyncRunCycleAdjuster(cap=25878.0), LabelGlobalSyncRunCycleAdjuster(factors={"central": 1.07})],
        trace=[],
        floor=0.2,
        ceiling=89051.4,
    )


@dataclass
class GlobalSyncRunCycleReport:
    """Totals of global sync run cycles by label."""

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


def build_global_sync_run_cycle_report(
    title: str,
    items: list[GlobalSyncRunCycle],
    clock: Clock,
) -> GlobalSyncRunCycleReport:
    groups: dict[str, list[GlobalSyncRunCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalSyncRunCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return GlobalSyncRunCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalSyncRunCycleWorkflow:
    """Moves global sync run cycles through their life cycle and keeps a journal of what it did."""

    store: GlobalSyncRunCycleStore
    validator: GlobalSyncRunCycleValidator
    clock: Clock
    journal: list[str]
    engine: GlobalSyncRunCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global sync run cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalSyncRunCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global sync run cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalSyncRunCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global sync run cycle {code} not found")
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


def new_global_sync_run_cycle_workflow(store: GlobalSyncRunCycleStore, clock: Clock) -> GlobalSyncRunCycleWorkflow:
    return GlobalSyncRunCycleWorkflow(
        store=store,
        validator=default_global_sync_run_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_global_sync_run_cycle_engine(),
    )


def global_sync_run_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73792.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73792.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_sync_run_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_global_sync_run_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-sync-run-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_sync_run_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
