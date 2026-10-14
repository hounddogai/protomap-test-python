"""Rollback plans: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackPlanStatus(StrEnum):
    """Where a rollback plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollbackPlan:
    """The record of a rollback plan and its current status."""

    code: str
    title: str
    schema_version: int
    job_id: str
    drift: float
    floor_value: float
    external_ref: str
    bytes_scanned: int
    sequence: int
    grace_days: int
    accuracy: float
    status: RollbackPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollbackPlanStatus) -> bool:
        match self.status:
            case RollbackPlanStatus.DRAFT:
                return next_ == RollbackPlanStatus.ACTIVE or next_ == RollbackPlanStatus.CLOSED
            case RollbackPlanStatus.PENDING:
                match next_:
                    case RollbackPlanStatus.ACTIVE:
                        return True
                return False
            case RollbackPlanStatus.ACTIVE:
                match next_:
                    case RollbackPlanStatus.SUSPENDED | RollbackPlanStatus.CLOSED:
                        return True
                return False
            case RollbackPlanStatus.SUSPENDED:
                match next_:
                    case RollbackPlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.sequence), 2)

    def copy(self) -> RollbackPlan:
        return RollbackPlan(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            job_id=self.job_id,
            drift=self.drift,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rollback_plan(code: str, title: str) -> RollbackPlan:
    """Starts a rollback plan in status draft."""
    return RollbackPlan(
        code=code,
        title=title,
        schema_version=0,
        job_id="",
        drift=0.0,
        floor_value=0.0,
        external_ref="",
        bytes_scanned=0,
        sequence=0,
        grace_days=0,
        accuracy=0.0,
        status=RollbackPlanStatus.DRAFT,
    )


class RollbackPlanRule(Protocol):
    """A rule a rollback plan must pass. Check returns its problems, or none."""

    def check(self, item: RollbackPlan) -> list[str]: ...


@dataclass
class RollbackPlanExternalRefLengthRule:
    max_length: int

    def check(self, item: RollbackPlan) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackPlanSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollbackPlan) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackPlanRequiredExternalRefRule:
    message: str

    def check(self, item: RollbackPlan) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackPlanAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: RollbackPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is expired"]
        return []


@dataclass
class RollbackPlanJobIdLengthRule:
    max_length: int

    def check(self, item: RollbackPlan) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollbackPlan) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackPlanValidator:
    """Runs every rule of a rollback plan."""

    rules: list[RollbackPlanRule]

    def validate(self, item: RollbackPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_plan_validator() -> RollbackPlanValidator:
    return RollbackPlanValidator(
        rules=[RollbackPlanExternalRefLengthRule(max_length=86400), RollbackPlanSchemaVersionRangeRule(min=32, max=3600), RollbackPlanRequiredExternalRefRule(message="rollback plan needs this field"), RollbackPlanAllowedJobIdRule(allowed=["legacy", "fallback", "scheduled"]), RollbackPlanJobIdLengthRule(max_length=3600), RollbackPlanDriftRangeRule(min=9.8, max=2291.9)],
    )


class RollbackPlanStore(Protocol):
    """Keeps rollback plans by code."""

    def find(self, code: str) -> RollbackPlan | None: ...

    def save(self, item: RollbackPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackPlan]: ...


@dataclass
class MemoryRollbackPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackPlan]
    order: list[str]

    def find(self, code: str) -> RollbackPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackPlan) -> None:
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

    def list(self) -> list[RollbackPlan]:
        out: list[RollbackPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_plan_store() -> RollbackPlanStore:
    return MemoryRollbackPlanStore(items={}, order=[])


@dataclass
class CachedRollbackPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackPlanStore
    entries: dict[str, RollbackPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackPlan]:
        return self.inner.list()


def new_cached_rollback_plan_store(inner: MemoryRollbackPlanStore, ttl: int, clock: Clock) -> RollbackPlanStore:
    return CachedRollbackPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackPlanQuery:
    """Selects rollback plans. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackPlan]) -> list[RollbackPlan]:
        matched: list[RollbackPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_plans(store: RollbackPlanStore, query: RollbackPlanQuery) -> list[RollbackPlan]:
    return query.apply(store.list())


class RollbackPlanFactor(Protocol):
    """One step of the rollback plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackPlan, value: float) -> float: ...


@dataclass
class TitleRollbackPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollbackPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollbackPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollbackPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollbackPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackPlanFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: RollbackPlan, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class RollbackPlanEngine:
    """Runs the rollback plan steps in order and keeps a trace of each."""

    steps: list[RollbackPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollbackPlan) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[RollbackPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rollback_plan_engine() -> RollbackPlanEngine:
    return RollbackPlanEngine(
        steps=[TitleRollbackPlanAdjuster(factors={"retail": 0.76, "online": 1.37}), RoundingRollbackPlanAdjuster(step=0.5), MinimumRollbackPlanAdjuster(minimum=12.3), CapRollbackPlanAdjuster(cap=39977.0), RollbackPlanFloorValueOffsetAdjuster(weight=1.07)],
        trace=[],
        floor=2.0,
        ceiling=11414.3,
    )


@dataclass
class RollbackPlanReport:
    """Totals of rollback plans by title."""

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


def build_rollback_plan_report(title: str, items: list[RollbackPlan], clock: Clock) -> RollbackPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollbackPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackPlanDesk:
    """Moves rollback plans through their life cycle and keeps a journal of what it did."""

    store: RollbackPlanStore
    validator: RollbackPlanValidator
    clock: Clock
    journal: list[str]
    engine: RollbackPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackPlanStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackPlanStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback plan {code} not found")
        result = self.engine.evaluate(item)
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


def new_rollback_plan_desk(store: RollbackPlanStore, clock: Clock) -> RollbackPlanDesk:
    return RollbackPlanDesk(
        store=store,
        validator=default_rollback_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_plan_engine(),
    )


def classify_rollback_plan(score: float) -> str:
    """Names the band a rollback plan score falls in."""
    if score < 14.2:
        return "watch"
    if score < 41.4:
        return "critical"
    if score < 46.6:
        return "medium"
    if score < 49.1:
        return "elevated"
    return "minimal"


def rollback_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
