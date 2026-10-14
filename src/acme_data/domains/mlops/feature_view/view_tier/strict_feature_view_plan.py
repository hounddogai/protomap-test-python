"""Strict feature view plans: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictFeatureViewPlanStatus(StrEnum):
    """Where a strict feature view plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictFeatureViewPlan:
    """One strict feature view plan, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    owner_team: str
    sample_rate: float
    currency: str
    minimum: float
    active: bool
    status: StrictFeatureViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictFeatureViewPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictFeatureViewPlanStatus) -> bool:
        match self.status:
            case StrictFeatureViewPlanStatus.NEW:
                match next_:
                    case StrictFeatureViewPlanStatus.RUNNING:
                        return True
                return False
            case StrictFeatureViewPlanStatus.QUEUED:
                match next_:
                    case StrictFeatureViewPlanStatus.FAILED:
                        return True
                return False
            case StrictFeatureViewPlanStatus.RUNNING:
                match next_:
                    case StrictFeatureViewPlanStatus.DONE | StrictFeatureViewPlanStatus.FAILED:
                        return True
                return False
            case StrictFeatureViewPlanStatus.DONE:
                return next_ == StrictFeatureViewPlanStatus.FAILED
        return False

    def move_to(self, next_: StrictFeatureViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict feature view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(self.minimum + self.sample_rate, 2)

    def copy(self) -> StrictFeatureViewPlan:
        return StrictFeatureViewPlan(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            sample_rate=self.sample_rate,
            currency=self.currency,
            minimum=self.minimum,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_feature_view_plan(code: str, name: str) -> StrictFeatureViewPlan:
    """Starts a strict feature view plan in status new."""
    return StrictFeatureViewPlan(
        code=code,
        name=name,
        owner_id="",
        owner_team="",
        sample_rate=0.0,
        currency="",
        minimum=0.0,
        active=False,
        status=StrictFeatureViewPlanStatus.NEW,
    )


class StrictFeatureViewPlanRule(Protocol):
    """A rule a strict feature view plan must pass. Check returns its problems, or none."""

    def check(self, item: StrictFeatureViewPlan) -> list[str]: ...


@dataclass
class StrictFeatureViewPlanNameLengthRule:
    max_length: int

    def check(self, item: StrictFeatureViewPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictFeatureViewPlanOwnerIdLengthRule:
    max_length: int

    def check(self, item: StrictFeatureViewPlan) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictFeatureViewPlanCodePrefixRule:
    prefix: str

    def check(self, item: StrictFeatureViewPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictFeatureViewPlanValidator:
    """Runs every rule of a strict feature view plan."""

    rules: list[StrictFeatureViewPlanRule]

    def validate(self, item: StrictFeatureViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictFeatureViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictFeatureViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_feature_view_plan_validator() -> StrictFeatureViewPlanValidator:
    return StrictFeatureViewPlanValidator(
        rules=[StrictFeatureViewPlanNameLengthRule(max_length=32), StrictFeatureViewPlanOwnerIdLengthRule(max_length=86400), StrictFeatureViewPlanCodePrefixRule(prefix="Q")],
    )


class StrictFeatureViewPlanStore(Protocol):
    """Keeps strict feature view plans by code."""

    def find(self, code: str) -> StrictFeatureViewPlan | None: ...

    def save(self, item: StrictFeatureViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictFeatureViewPlan]: ...


@dataclass
class MemoryStrictFeatureViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictFeatureViewPlan]
    order: list[str]

    def find(self, code: str) -> StrictFeatureViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictFeatureViewPlan) -> None:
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

    def list(self) -> list[StrictFeatureViewPlan]:
        out: list[StrictFeatureViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_feature_view_plan_store() -> StrictFeatureViewPlanStore:
    return MemoryStrictFeatureViewPlanStore(items={}, order=[])


@dataclass
class CachedStrictFeatureViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictFeatureViewPlanStore
    entries: dict[str, StrictFeatureViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictFeatureViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictFeatureViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictFeatureViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictFeatureViewPlan]:
        return self.inner.list()


def new_cached_strict_feature_view_plan_store(
    inner: MemoryStrictFeatureViewPlanStore,
    ttl: int,
    clock: Clock,
) -> StrictFeatureViewPlanStore:
    return CachedStrictFeatureViewPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictFeatureViewPlanQuery:
    """Selects strict feature view plans. Empty fields match all."""

    owner_team: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictFeatureViewPlan) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictFeatureViewPlan]) -> list[StrictFeatureViewPlan]:
        matched: list[StrictFeatureViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_feature_view_plans(
    store: StrictFeatureViewPlanStore,
    query: StrictFeatureViewPlanQuery,
) -> list[StrictFeatureViewPlan]:
    return query.apply(store.list())


class StrictFeatureViewPlanStep(Protocol):
    """One step of the strict feature view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float: ...


@dataclass
class TieredStrictFeatureViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictFeatureViewPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictFeatureViewPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamStrictFeatureViewPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictFeatureViewPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictFeatureViewPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictFeatureViewPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictFeatureViewPlanEngine:
    """Runs the strict feature view plan steps in order and keeps a trace of each."""

    steps: list[StrictFeatureViewPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictFeatureViewPlan) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictFeatureViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_feature_view_plan_engine(flags: Registry) -> StrictFeatureViewPlanEngine:
    return StrictFeatureViewPlanEngine(
        steps=[TieredStrictFeatureViewPlanAdjuster(bounds=[2819.0, 3080.0], rates=[0.81, 0.83]), MinimumStrictFeatureViewPlanAdjuster(minimum=18.0), FlaggedStrictFeatureViewPlanAdjuster(flags=flags, flag="strict-feature-view-plan-batched", percent=3.0), OwnerTeamStrictFeatureViewPlanAdjuster(factors={"retail": 1.39, "south": 1.11, "east": 1.19}), CapStrictFeatureViewPlanAdjuster(cap=18511.0), PercentStrictFeatureViewPlanAdjuster(percent=-10.9)],
        trace=[],
        floor=2.3,
        ceiling=49715.4,
    )


@dataclass
class StrictFeatureViewPlanView:
    """How screens and exports show a strict feature view plan."""

    code_text: str
    name: str
    owner_id: str
    owner_team_text: str
    sample_rate: str
    currency_text: str
    minimum: str
    active_text: str
    status_label: str


def to_strict_feature_view_plan_view(item: StrictFeatureViewPlan) -> StrictFeatureViewPlanView:
    return StrictFeatureViewPlanView(
        code_text=item.code,
        name=item.name,
        owner_id=item.owner_id,
        owner_team_text=item.owner_team,
        sample_rate=format(item.sample_rate, ".2f"),
        currency_text=item.currency,
        minimum=format(item.minimum, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_feature_view_plan_views(items: list[StrictFeatureViewPlan]) -> list[StrictFeatureViewPlanView]:
    views: list[StrictFeatureViewPlanView] = []
    for item in items:
        views.append(to_strict_feature_view_plan_view(item))
    return views


def sum_strict_feature_view_plan_view(view: StrictFeatureViewPlanView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_minimum = float(view.minimum)
    return parsed_sample_rate + parsed_minimum


@dataclass
class StrictFeatureViewPlanReport:
    """Totals of strict feature view plans by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_strict_feature_view_plan_report(
    title: str,
    items: list[StrictFeatureViewPlan],
    clock: Clock,
) -> StrictFeatureViewPlanReport:
    groups: dict[str, list[StrictFeatureViewPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictFeatureViewPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return StrictFeatureViewPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictFeatureViewPlanCoordinator:
    """Moves strict feature view plans through their life cycle and keeps a journal of what it did."""

    store: StrictFeatureViewPlanStore
    validator: StrictFeatureViewPlanValidator
    clock: Clock
    journal: list[str]
    engine: StrictFeatureViewPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict feature view plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictFeatureViewPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict feature view plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictFeatureViewPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict feature view plan {code} not found")
        result = self.engine.price(item)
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


def new_strict_feature_view_plan_coordinator(
    store: StrictFeatureViewPlanStore,
    clock: Clock,
    flags: Registry,
) -> StrictFeatureViewPlanCoordinator:
    return StrictFeatureViewPlanCoordinator(
        store=store,
        validator=default_strict_feature_view_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_feature_view_plan_engine(flags),
    )


def classify_strict_feature_view_plan(score: float) -> str:
    """Names the band a strict feature view plan score falls in."""
    if score < 20.7:
        return "high"
    if score < 23.6:
        return "elevated"
    if score < 27.8:
        return "low"
    if score < 87.6:
        return "watch"
    return "ok"


def strict_feature_view_plan_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
