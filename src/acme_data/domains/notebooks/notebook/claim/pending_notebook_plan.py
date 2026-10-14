"""Pending notebook plans: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_policy.rolling_snapshot_estimate import (
    RollingSnapshotEstimate,
    rolling_snapshot_estimate_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingNotebookPlanStatus(StrEnum):
    """Where a pending notebook plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingNotebookPlan:
    """A pending notebook plan. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    sample_rate: float
    ceiling: float
    segment: str
    status: PendingNotebookPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingNotebookPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingNotebookPlanStatus) -> bool:
        match self.status:
            case PendingNotebookPlanStatus.DRAFT:
                return next_ == PendingNotebookPlanStatus.CLOSED
            case PendingNotebookPlanStatus.PENDING:
                return next_ == PendingNotebookPlanStatus.ACTIVE or next_ == PendingNotebookPlanStatus.CLOSED
            case PendingNotebookPlanStatus.ACTIVE:
                return next_ == PendingNotebookPlanStatus.CLOSED
            case PendingNotebookPlanStatus.SUSPENDED:
                return next_ == PendingNotebookPlanStatus.CLOSED
        return False

    def move_to(self, next_: PendingNotebookPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending notebook plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending notebook plan'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.ceiling * float(self.duration_minutes), 2)

    def copy(self) -> PendingNotebookPlan:
        return PendingNotebookPlan(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_notebook_plan(code: str, title: str) -> PendingNotebookPlan:
    """Starts a pending notebook plan in status draft."""
    return PendingNotebookPlan(
        code=code,
        title=title,
        duration_minutes=0,
        sample_rate=0.0,
        ceiling=0.0,
        segment="",
        status=PendingNotebookPlanStatus.DRAFT,
    )


class PendingNotebookPlanRule(Protocol):
    """A rule a pending notebook plan must pass. Check returns its problems, or none."""

    def check(self, item: PendingNotebookPlan) -> list[str]: ...


@dataclass
class PendingNotebookPlanCodeLengthRule:
    max_length: int

    def check(self, item: PendingNotebookPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingNotebookPlanAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: PendingNotebookPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is duplicated"]
        return []


@dataclass
class PendingNotebookPlanDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PendingNotebookPlan) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingNotebookPlanCodePrefixRule:
    prefix: str

    def check(self, item: PendingNotebookPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingNotebookPlanRequiredSegmentRule:
    message: str

    def check(self, item: PendingNotebookPlan) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingNotebookPlanCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PendingNotebookPlan) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingNotebookPlanValidator:
    """Runs every rule of a pending notebook plan."""

    rules: list[PendingNotebookPlanRule]

    def validate(self, item: PendingNotebookPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingNotebookPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingNotebookPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_notebook_plan_validator() -> PendingNotebookPlanValidator:
    return PendingNotebookPlanValidator(
        rules=[PendingNotebookPlanCodeLengthRule(max_length=120), PendingNotebookPlanAllowedSegmentRule(allowed=["regional"]), PendingNotebookPlanDurationMinutesRangeRule(min=16, max=1000), PendingNotebookPlanCodePrefixRule(prefix="REF"), PendingNotebookPlanRequiredSegmentRule(message="pending notebook plan needs an entry"), PendingNotebookPlanCeilingRangeRule(min=7.0, max=1014.9)],
    )


class PendingNotebookPlanStore(Protocol):
    """Keeps pending notebook plans by code."""

    def find(self, code: str) -> PendingNotebookPlan | None: ...

    def save(self, item: PendingNotebookPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingNotebookPlan]: ...


@dataclass
class MemoryPendingNotebookPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingNotebookPlan]
    order: list[str]

    def find(self, code: str) -> PendingNotebookPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingNotebookPlan) -> None:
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

    def list(self) -> list[PendingNotebookPlan]:
        out: list[PendingNotebookPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_notebook_plan_store() -> PendingNotebookPlanStore:
    return MemoryPendingNotebookPlanStore(items={}, order=[])


@dataclass
class CachedPendingNotebookPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingNotebookPlanStore
    entries: dict[str, PendingNotebookPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingNotebookPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingNotebookPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingNotebookPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingNotebookPlan]:
        return self.inner.list()


def new_cached_pending_notebook_plan_store(
    inner: MemoryPendingNotebookPlanStore,
    ttl: int,
    clock: Clock,
) -> PendingNotebookPlanStore:
    return CachedPendingNotebookPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingNotebookPlanQuery:
    """Selects pending notebook plans. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingNotebookPlan) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingNotebookPlan]) -> list[PendingNotebookPlan]:
        matched: list[PendingNotebookPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_notebook_plans(
    store: PendingNotebookPlanStore,
    query: PendingNotebookPlanQuery,
) -> list[PendingNotebookPlan]:
    return query.apply(store.list())


class PendingNotebookPlanStep(Protocol):
    """One step of the pending notebook plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingNotebookPlan, value: float) -> float: ...


@dataclass
class TieredPendingNotebookPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingNotebookPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingNotebookPlanSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PendingNotebookPlan, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class SegmentPendingNotebookPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingNotebookPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingNotebookPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingNotebookPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingNotebookPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingNotebookPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingNotebookPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingNotebookPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingNotebookPlanEngine:
    """Runs the pending notebook plan steps in order and keeps a trace of each."""

    steps: list[PendingNotebookPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingNotebookPlan) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingNotebookPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_notebook_plan_engine() -> PendingNotebookPlanEngine:
    return PendingNotebookPlanEngine(
        steps=[TieredPendingNotebookPlanAdjuster(bounds=[1513.0, 7369.0], rates=[1.03, 1.02]), PendingNotebookPlanSampleRateOffsetAdjuster(weight=0.35), SegmentPendingNotebookPlanAdjuster(factors={"south": 1.13}), RoundingPendingNotebookPlanAdjuster(step=5.0), CapPendingNotebookPlanAdjuster(cap=36883.0), MinimumPendingNotebookPlanAdjuster(minimum=24.1)],
        trace=[],
        floor=0.2,
        ceiling=43654.1,
    )


@dataclass
class PendingNotebookPlanView:
    """How screens and exports show a pending notebook plan."""

    code: str
    title: str
    duration_minutes: str
    sample_rate: str
    ceiling: str
    segment: str
    status_label: str


def to_pending_notebook_plan_view(item: PendingNotebookPlan) -> PendingNotebookPlanView:
    return PendingNotebookPlanView(
        code=item.code,
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        sample_rate=format(item.sample_rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_pending_notebook_plan_views(items: list[PendingNotebookPlan]) -> list[PendingNotebookPlanView]:
    views: list[PendingNotebookPlanView] = []
    for item in items:
        views.append(to_pending_notebook_plan_view(item))
    return views


def sum_pending_notebook_plan_view(view: PendingNotebookPlanView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sample_rate = float(view.sample_rate)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_duration_minutes) + parsed_sample_rate + parsed_ceiling


@dataclass
class PendingNotebookPlanReport:
    """Totals of pending notebook plans by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_pending_notebook_plan_report(
    title: str,
    items: list[PendingNotebookPlan],
    clock: Clock,
) -> PendingNotebookPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingNotebookPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingNotebookPlanDesk:
    """Moves pending notebook plans through their life cycle and keeps a journal of what it did."""

    store: PendingNotebookPlanStore
    validator: PendingNotebookPlanValidator
    clock: Clock
    journal: list[str]
    engine: PendingNotebookPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending notebook plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingNotebookPlanStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending notebook plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingNotebookPlanStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending notebook plan {code} not found")
        result = self.engine.run(item)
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


def new_pending_notebook_plan_desk(store: PendingNotebookPlanStore, clock: Clock) -> PendingNotebookPlanDesk:
    return PendingNotebookPlanDesk(
        store=store,
        validator=default_pending_notebook_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_notebook_plan_engine(),
    )


def probe_pending_notebook_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-notebook-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_pending_notebook_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_pending_notebook_plan_code(code: str) -> str:
    """Puts a pending notebook plan code in its canonical PNP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PNP-"):
        return clean
    return f"PNP-{clean.replace(' ', '-')}"


def pending_notebook_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_snapshot_estimates_for_plan(items: list[RollingSnapshotEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_pending_notebook_plans_from_estimate(items: list[RollingSnapshotEstimate]) -> list[PendingNotebookPlan]:
    out: list[PendingNotebookPlan] = []
    for item in items:
        derived = new_pending_notebook_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_pending_notebook_plan(item: PendingNotebookPlan) -> float:
    return rolling_snapshot_estimate_weight(1, True)
