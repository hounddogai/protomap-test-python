"""Default cursor plans: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultCursorPlanStatus(StrEnum):
    """Where a default cursor plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultCursorPlan:
    """One default cursor plan, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    revision: int
    grace_days: int
    partition: str
    retries: int
    label: str
    priority: int
    schema_version: int
    owner_team: str
    status: DefaultCursorPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCursorPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultCursorPlanStatus) -> bool:
        match self.status:
            case DefaultCursorPlanStatus.PROPOSED:
                match next_:
                    case DefaultCursorPlanStatus.REJECTED | DefaultCursorPlanStatus.WITHDRAWN:
                        return True
                return False
            case DefaultCursorPlanStatus.APPROVED:
                return next_ == DefaultCursorPlanStatus.REJECTED or next_ == DefaultCursorPlanStatus.WITHDRAWN
            case DefaultCursorPlanStatus.REJECTED:
                match next_:
                    case DefaultCursorPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCursorPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cursor plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.revision) + float(self.priority), 2)

    def copy(self) -> DefaultCursorPlan:
        return DefaultCursorPlan(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            revision=self.revision,
            grace_days=self.grace_days,
            partition=self.partition,
            retries=self.retries,
            label=self.label,
            priority=self.priority,
            schema_version=self.schema_version,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_cursor_plan(code: str, title: str) -> DefaultCursorPlan:
    """Starts a default cursor plan in status proposed."""
    return DefaultCursorPlan(
        code=code,
        title=title,
        maximum=0.0,
        revision=0,
        grace_days=0,
        partition="",
        retries=0,
        label="",
        priority=0,
        schema_version=0,
        owner_team="",
        status=DefaultCursorPlanStatus.PROPOSED,
    )


class DefaultCursorPlanRule(Protocol):
    """A rule a default cursor plan must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCursorPlan) -> list[str]: ...


@dataclass
class DefaultCursorPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCursorPlanRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCursorPlan) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class DefaultCursorPlanPartitionLengthRule:
    max_length: int

    def check(self, item: DefaultCursorPlan) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCursorPlanValidator:
    """Runs every rule of a default cursor plan."""

    rules: list[DefaultCursorPlanRule]

    def validate(self, item: DefaultCursorPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCursorPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCursorPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cursor_plan_validator() -> DefaultCursorPlanValidator:
    return DefaultCursorPlanValidator(
        rules=[DefaultCursorPlanGraceDaysRangeRule(min=80, max=80), DefaultCursorPlanRetriesRangeRule(min=1000, max=3600), DefaultCursorPlanPartitionLengthRule(max_length=32)],
    )


class DefaultCursorPlanStore(Protocol):
    """Keeps default cursor plans by code."""

    def find(self, code: str) -> DefaultCursorPlan | None: ...

    def save(self, item: DefaultCursorPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCursorPlan]: ...


@dataclass
class MemoryDefaultCursorPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCursorPlan]
    order: list[str]

    def find(self, code: str) -> DefaultCursorPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCursorPlan) -> None:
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

    def list(self) -> list[DefaultCursorPlan]:
        out: list[DefaultCursorPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cursor_plan_store() -> DefaultCursorPlanStore:
    return MemoryDefaultCursorPlanStore(items={}, order=[])


@dataclass
class CachedDefaultCursorPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCursorPlanStore
    entries: dict[str, DefaultCursorPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCursorPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCursorPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCursorPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCursorPlan]:
        return self.inner.list()


def new_cached_default_cursor_plan_store(
    inner: MemoryDefaultCursorPlanStore,
    ttl: int,
    clock: Clock,
) -> DefaultCursorPlanStore:
    return CachedDefaultCursorPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultCursorPlanQuery:
    """Selects default cursor plans. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCursorPlan) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCursorPlan]) -> list[DefaultCursorPlan]:
        matched: list[DefaultCursorPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cursor_plans(
    store: DefaultCursorPlanStore,
    query: DefaultCursorPlanQuery,
) -> list[DefaultCursorPlan]:
    return query.apply(store.list())


class DefaultCursorPlanAdjuster(Protocol):
    """One step of the default cursor plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCursorPlan, value: float) -> float: ...


@dataclass
class DefaultCursorPlanRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DefaultCursorPlan, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class TieredDefaultCursorPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCursorPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultCursorPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultCursorPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultCursorPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultCursorPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultCursorPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultCursorPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultCursorPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCursorPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultCursorPlanEngine:
    """Runs the default cursor plan steps in order and keeps a trace of each."""

    steps: list[DefaultCursorPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultCursorPlan) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCursorPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_cursor_plan_engine(flags: Registry) -> DefaultCursorPlanEngine:
    return DefaultCursorPlanEngine(
        steps=[DefaultCursorPlanRevisionOffsetAdjuster(weight=1.72), TieredDefaultCursorPlanAdjuster(bounds=[103.0, 780.0, 9066.0, 9990.0], rates=[0.83, 1.08, 1.12, 0.96]), MinimumDefaultCursorPlanAdjuster(minimum=9.2), FlaggedDefaultCursorPlanAdjuster(flags=flags, flag="default-cursor-plan-strict", percent=-8.1), RoundingDefaultCursorPlanAdjuster(step=0.05), PercentDefaultCursorPlanAdjuster(percent=11.9)],
        trace=[],
        floor=2.9,
        ceiling=8179.9,
    )


@dataclass
class DefaultCursorPlanView:
    """How screens and exports show a default cursor plan."""

    code_text: str
    title: str
    maximum: str
    revision: str
    grace_days_text: str
    partition: str
    retries: str
    label_text: str
    priority: str
    schema_version: str
    owner_team: str
    status_label: str


def to_default_cursor_plan_view(item: DefaultCursorPlan) -> DefaultCursorPlanView:
    return DefaultCursorPlanView(
        code_text=item.code,
        title=truncate(item.title, 80),
        maximum=format(item.maximum, ".2f"),
        revision=str(item.revision),
        grace_days_text=str(item.grace_days),
        partition=item.partition,
        retries=str(item.retries),
        label_text=item.label,
        priority=str(item.priority),
        schema_version=str(item.schema_version),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_default_cursor_plan_views(items: list[DefaultCursorPlan]) -> list[DefaultCursorPlanView]:
    views: list[DefaultCursorPlanView] = []
    for item in items:
        views.append(to_default_cursor_plan_view(item))
    return views


def sum_default_cursor_plan_view(view: DefaultCursorPlanView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_revision = int(view.revision)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_maximum + float(parsed_revision) + float(parsed_grace_days)


@dataclass
class DefaultCursorPlanService:
    """Moves default cursor plans through their life cycle and keeps a journal of what it did."""

    store: DefaultCursorPlanStore
    validator: DefaultCursorPlanValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCursorPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCursorPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCursorPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cursor plan {code} not found")
        result = self.engine.compute(item)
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


def new_default_cursor_plan_service(
    store: DefaultCursorPlanStore,
    clock: Clock,
    flags: Registry,
) -> DefaultCursorPlanService:
    return DefaultCursorPlanService(
        store=store,
        validator=default_default_cursor_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_default_cursor_plan_engine(flags),
    )


def default_cursor_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_default_cursor_plan_code(code: str) -> str:
    """Puts a default cursor plan code in its canonical DCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCP-"):
        return clean
    return f"DCP-{clean.replace(' ', '-')}"


def probe_default_cursor_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cursor-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
