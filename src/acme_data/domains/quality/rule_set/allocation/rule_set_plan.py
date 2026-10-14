"""Rule set plans: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetPlanStatus(StrEnum):
    """Where a rule set plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RuleSetPlan:
    """A rule set plan. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    starts_at: int
    ends_at: int
    partition: str
    limit: int
    duration_minutes: int
    timezone: str
    budget: float
    status: RuleSetPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetPlanStatus) -> bool:
        match self.status:
            case RuleSetPlanStatus.CREATED:
                return next_ == RuleSetPlanStatus.PUBLISHED or next_ == RuleSetPlanStatus.RETIRED
            case RuleSetPlanStatus.VALIDATED:
                match next_:
                    case RuleSetPlanStatus.PUBLISHED:
                        return True
                return False
            case RuleSetPlanStatus.PUBLISHED:
                match next_:
                    case RuleSetPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.duration_minutes) - self.budget, 2)

    def copy(self) -> RuleSetPlan:
        return RuleSetPlan(
            code=self.code,
            name=self.name,
            archived=self.archived,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            partition=self.partition,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            timezone=self.timezone,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_plan(code: str, name: str) -> RuleSetPlan:
    """Starts a rule set plan in status created."""
    return RuleSetPlan(
        code=code,
        name=name,
        archived=False,
        starts_at=0,
        ends_at=0,
        partition="",
        limit=0,
        duration_minutes=0,
        timezone="",
        budget=0.0,
        status=RuleSetPlanStatus.CREATED,
    )


class RuleSetPlanRule(Protocol):
    """A rule a rule set plan must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetPlan) -> list[str]: ...


@dataclass
class RuleSetPlanAllowedNameRule:
    allowed: list[str]

    def check(self, item: RuleSetPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class RuleSetPlanRequiredCodeRule:
    message: str

    def check(self, item: RuleSetPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetPlanEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetPlan) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetPlanValidator:
    """Runs every rule of a rule set plan."""

    rules: list[RuleSetPlanRule]

    def validate(self, item: RuleSetPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_plan_validator() -> RuleSetPlanValidator:
    return RuleSetPlanValidator(
        rules=[RuleSetPlanAllowedNameRule(allowed=["weighted", "primary", "manual"]), RuleSetPlanRequiredCodeRule(message="rule set plan needs an entry"), RuleSetPlanEndsAtRangeRule(min=64, max=120)],
    )


class RuleSetPlanStore(Protocol):
    """Keeps rule set plans by code."""

    def find(self, code: str) -> RuleSetPlan | None: ...

    def save(self, item: RuleSetPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetPlan]: ...


@dataclass
class MemoryRuleSetPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetPlan]
    order: list[str]

    def find(self, code: str) -> RuleSetPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetPlan) -> None:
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

    def list(self) -> list[RuleSetPlan]:
        out: list[RuleSetPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_plan_store() -> RuleSetPlanStore:
    return MemoryRuleSetPlanStore(items={}, order=[])


@dataclass
class CachedRuleSetPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetPlanStore
    entries: dict[str, RuleSetPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetPlan]:
        return self.inner.list()


def new_cached_rule_set_plan_store(inner: MemoryRuleSetPlanStore, ttl: int, clock: Clock) -> RuleSetPlanStore:
    return CachedRuleSetPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetPlanQuery:
    """Selects rule set plans. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetPlan]) -> list[RuleSetPlan]:
        matched: list[RuleSetPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_plans(store: RuleSetPlanStore, query: RuleSetPlanQuery) -> list[RuleSetPlan]:
    return query.apply(store.list())


class RuleSetPlanStep(Protocol):
    """One step of the rule set plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetPlan, value: float) -> float: ...


@dataclass
class PercentRuleSetPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RuleSetPlanStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: RuleSetPlan, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class RoundingRuleSetPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetPlanEngine:
    """Runs the rule set plan steps in order and keeps a trace of each."""

    steps: list[RuleSetPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetPlan) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[RuleSetPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_plan_engine() -> RuleSetPlanEngine:
    return RuleSetPlanEngine(
        steps=[PercentRuleSetPlanAdjuster(percent=7.5), CapRuleSetPlanAdjuster(cap=7677.0), RuleSetPlanStartsAtOffsetAdjuster(weight=0.22), RoundingRuleSetPlanAdjuster(step=1.0)],
        trace=[],
        floor=3.6,
        ceiling=22547.4,
    )


@dataclass
class RuleSetPlanView:
    """How screens and exports show a rule set plan."""

    code: str
    name: str
    archived: str
    starts_at: str
    ends_at: str
    partition_text: str
    limit: str
    duration_minutes_text: str
    timezone_text: str
    budget: str
    status_label: str


def to_rule_set_plan_view(item: RuleSetPlan) -> RuleSetPlanView:
    return RuleSetPlanView(
        code=item.code,
        name=item.name,
        archived=f"{item.archived}",
        starts_at=str(item.starts_at),
        ends_at=str(item.ends_at),
        partition_text=item.partition,
        limit=str(item.limit),
        duration_minutes_text=str(item.duration_minutes),
        timezone_text=item.timezone,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_plan_views(items: list[RuleSetPlan]) -> list[RuleSetPlanView]:
    views: list[RuleSetPlanView] = []
    for item in items:
        views.append(to_rule_set_plan_view(item))
    return views


def sum_rule_set_plan_view(view: RuleSetPlanView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ends_at = int(view.ends_at)
    parsed_limit = int(view.limit)
    return float(parsed_starts_at) + float(parsed_ends_at) + float(parsed_limit)


@dataclass
class RuleSetPlanReport:
    """Totals of rule set plans by name."""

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


def build_rule_set_plan_report(title: str, items: list[RuleSetPlan], clock: Clock) -> RuleSetPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetPlanCoordinator:
    """Moves rule set plans through their life cycle and keeps a journal of what it did."""

    store: RuleSetPlanStore
    validator: RuleSetPlanValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetPlanStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetPlanStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set plan {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rule_set_plan_coordinator(store: RuleSetPlanStore, clock: Clock) -> RuleSetPlanCoordinator:
    return RuleSetPlanCoordinator(
        store=store,
        validator=default_rule_set_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_plan_engine(),
    )


def rule_set_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rule_set_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_rule_set_plan(score: float) -> str:
    """Names the band a rule set plan score falls in."""
    if score < 1.3:
        return "critical"
    if score < 32.6:
        return "minimal"
    if score < 83.0:
        return "watch"
    return "elevated"
