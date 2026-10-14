"""Glossary term plans: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermPlanStatus(StrEnum):
    """Where a glossary term plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlossaryTermPlan:
    """One glossary term plan, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    unit: str
    description: str
    score: float
    status: GlossaryTermPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermPlanStatus) -> bool:
        match self.status:
            case GlossaryTermPlanStatus.DRAFT:
                match next_:
                    case GlossaryTermPlanStatus.ACTIVE | GlossaryTermPlanStatus.CLOSED:
                        return True
                return False
            case GlossaryTermPlanStatus.PENDING:
                return next_ == GlossaryTermPlanStatus.ACTIVE or next_ == GlossaryTermPlanStatus.SUSPENDED
            case GlossaryTermPlanStatus.ACTIVE:
                return next_ == GlossaryTermPlanStatus.CLOSED
            case GlossaryTermPlanStatus.SUSPENDED:
                match next_:
                    case GlossaryTermPlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> GlossaryTermPlan:
        return GlossaryTermPlan(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            unit=self.unit,
            description=self.description,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_glossary_term_plan(code: str, label: str) -> GlossaryTermPlan:
    """Starts a glossary term plan in status draft."""
    return GlossaryTermPlan(
        code=code,
        label=label,
        external_ref="",
        unit="",
        description="",
        score=0.0,
        status=GlossaryTermPlanStatus.DRAFT,
    )


class GlossaryTermPlanRule(Protocol):
    """A rule a glossary term plan must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermPlan) -> list[str]: ...


@dataclass
class GlossaryTermPlanUnitLengthRule:
    max_length: int

    def check(self, item: GlossaryTermPlan) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermPlanAllowedUnitRule:
    allowed: list[str]

    def check(self, item: GlossaryTermPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is above maximum"]
        return []


@dataclass
class GlossaryTermPlanRequiredUnitRule:
    message: str

    def check(self, item: GlossaryTermPlan) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermPlanCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermPlanValidator:
    """Runs every rule of a glossary term plan."""

    rules: list[GlossaryTermPlanRule]

    def validate(self, item: GlossaryTermPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_plan_validator() -> GlossaryTermPlanValidator:
    return GlossaryTermPlanValidator(
        rules=[GlossaryTermPlanUnitLengthRule(max_length=64), GlossaryTermPlanAllowedUnitRule(allowed=["primary", "adaptive", "regional"]), GlossaryTermPlanRequiredUnitRule(message="glossary term plan needs this field"), GlossaryTermPlanCodePrefixRule(prefix="OPS")],
    )


class GlossaryTermPlanStore(Protocol):
    """Keeps glossary term plans by code."""

    def find(self, code: str) -> GlossaryTermPlan | None: ...

    def save(self, item: GlossaryTermPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermPlan]: ...


@dataclass
class MemoryGlossaryTermPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermPlan]
    order: list[str]

    def find(self, code: str) -> GlossaryTermPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermPlan) -> None:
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

    def list(self) -> list[GlossaryTermPlan]:
        out: list[GlossaryTermPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_plan_store() -> GlossaryTermPlanStore:
    return MemoryGlossaryTermPlanStore(items={}, order=[])


@dataclass
class CachedGlossaryTermPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermPlanStore
    entries: dict[str, GlossaryTermPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermPlan]:
        return self.inner.list()


def new_cached_glossary_term_plan_store(
    inner: MemoryGlossaryTermPlanStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermPlanStore:
    return CachedGlossaryTermPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermPlanQuery:
    """Selects glossary term plans. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermPlan) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermPlan]) -> list[GlossaryTermPlan]:
        matched: list[GlossaryTermPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_plans(store: GlossaryTermPlanStore, query: GlossaryTermPlanQuery) -> list[GlossaryTermPlan]:
    return query.apply(store.list())


class GlossaryTermPlanAdjuster(Protocol):
    """One step of the glossary term plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermPlan, value: float) -> float: ...


@dataclass
class GlossaryTermPlanScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: GlossaryTermPlan, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredGlossaryTermPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlossaryTermPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlossaryTermPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlossaryTermPlanEngine:
    """Runs the glossary term plan steps in order and keeps a trace of each."""

    steps: list[GlossaryTermPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermPlan) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_plan_engine(flags: Registry) -> GlossaryTermPlanEngine:
    return GlossaryTermPlanEngine(
        steps=[GlossaryTermPlanScoreOffsetAdjuster(weight=1.78), TieredGlossaryTermPlanAdjuster(bounds=[182.0, 5618.0, 6826.0, 9255.0], rates=[0.93, 1.15, 0.94, 0.87]), CapGlossaryTermPlanAdjuster(cap=49877.0), FlaggedGlossaryTermPlanAdjuster(flags=flags, flag="glossary-term-plan-weighted", percent=-9.5)],
        trace=[],
        floor=5.0,
        ceiling=69932.5,
    )


@dataclass
class GlossaryTermPlanReport:
    """Totals of glossary term plans by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_glossary_term_plan_report(
    title: str,
    items: list[GlossaryTermPlan],
    clock: Clock,
) -> GlossaryTermPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlossaryTermPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermPlanManager:
    """Moves glossary term plans through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermPlanStore
    validator: GlossaryTermPlanValidator
    clock: Clock
    journal: list[str]
    engine: GlossaryTermPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermPlanStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermPlanStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term plan {code} not found")
        result = self.engine.evaluate(item)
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


def new_glossary_term_plan_manager(
    store: GlossaryTermPlanStore,
    clock: Clock,
    flags: Registry,
) -> GlossaryTermPlanManager:
    return GlossaryTermPlanManager(
        store=store,
        validator=default_glossary_term_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_glossary_term_plan_engine(flags),
    )


def glossary_term_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def glossary_term_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def glossary_term_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_glossary_term_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
