"""Default query plan rules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultQueryPlanRuleStatus(StrEnum):
    """Where a default query plan rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultQueryPlanRule:
    """One default query plan rule, with what the planners need to act on it."""

    code: str
    name: str
    updated_at: int
    column: str
    attempts: int
    feature_name: str
    description: str
    bytes_scanned: int
    discount: float
    status: DefaultQueryPlanRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryPlanRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryPlanRuleStatus) -> bool:
        match self.status:
            case DefaultQueryPlanRuleStatus.IDLE:
                match next_:
                    case DefaultQueryPlanRuleStatus.STOPPED:
                        return True
                return False
            case DefaultQueryPlanRuleStatus.WARMING:
                return next_ == DefaultQueryPlanRuleStatus.STOPPED
            case DefaultQueryPlanRuleStatus.READY:
                match next_:
                    case DefaultQueryPlanRuleStatus.STOPPED:
                        return True
                return False
            case DefaultQueryPlanRuleStatus.DRAINING:
                return next_ == DefaultQueryPlanRuleStatus.STOPPED
        return False

    def move_to(self, next_: DefaultQueryPlanRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query plan rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.discount, 2)

    def copy(self) -> DefaultQueryPlanRule:
        return DefaultQueryPlanRule(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            column=self.column,
            attempts=self.attempts,
            feature_name=self.feature_name,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_query_plan_rule(code: str, name: str) -> DefaultQueryPlanRule:
    """Starts a default query plan rule in status idle."""
    return DefaultQueryPlanRule(
        code=code,
        name=name,
        updated_at=0,
        column="",
        attempts=0,
        feature_name="",
        description="",
        bytes_scanned=0,
        discount=0.0,
        status=DefaultQueryPlanRuleStatus.IDLE,
    )


class DefaultQueryPlanRuleRule(Protocol):
    """A rule a default query plan rule must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryPlanRule) -> list[str]: ...


@dataclass
class DefaultQueryPlanRuleFeatureNameLengthRule:
    max_length: int

    def check(self, item: DefaultQueryPlanRule) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryPlanRuleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultQueryPlanRule) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultQueryPlanRuleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultQueryPlanRule) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class DefaultQueryPlanRuleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultQueryPlanRule) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultQueryPlanRuleRequiredColumnRule:
    message: str

    def check(self, item: DefaultQueryPlanRule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryPlanRuleColumnLengthRule:
    max_length: int

    def check(self, item: DefaultQueryPlanRule) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryPlanRuleValidator:
    """Runs every rule of a default query plan rule."""

    rules: list[DefaultQueryPlanRuleRule]

    def validate(self, item: DefaultQueryPlanRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryPlanRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryPlanRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_plan_rule_validator() -> DefaultQueryPlanRuleValidator:
    return DefaultQueryPlanRuleValidator(
        rules=[DefaultQueryPlanRuleFeatureNameLengthRule(max_length=1000), DefaultQueryPlanRuleDiscountRangeRule(min=9.8, max=2061.0), DefaultQueryPlanRuleUpdatedAtRangeRule(min=32, max=80), DefaultQueryPlanRuleBytesScannedRangeRule(min=64, max=3600), DefaultQueryPlanRuleRequiredColumnRule(message="default query plan rule needs an entry"), DefaultQueryPlanRuleColumnLengthRule(max_length=32)],
    )


class DefaultQueryPlanRuleStore(Protocol):
    """Keeps default query plan rules by code."""

    def find(self, code: str) -> DefaultQueryPlanRule | None: ...

    def save(self, item: DefaultQueryPlanRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryPlanRule]: ...


@dataclass
class MemoryDefaultQueryPlanRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryPlanRule]
    order: list[str]

    def find(self, code: str) -> DefaultQueryPlanRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryPlanRule) -> None:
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

    def list(self) -> list[DefaultQueryPlanRule]:
        out: list[DefaultQueryPlanRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_plan_rule_store() -> DefaultQueryPlanRuleStore:
    return MemoryDefaultQueryPlanRuleStore(items={}, order=[])


@dataclass
class CachedDefaultQueryPlanRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryPlanRuleStore
    entries: dict[str, DefaultQueryPlanRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryPlanRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryPlanRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryPlanRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryPlanRule]:
        return self.inner.list()


def new_cached_default_query_plan_rule_store(
    inner: MemoryDefaultQueryPlanRuleStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryPlanRuleStore:
    return CachedDefaultQueryPlanRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryPlanRuleQuery:
    """Selects default query plan rules. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryPlanRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryPlanRule]) -> list[DefaultQueryPlanRule]:
        matched: list[DefaultQueryPlanRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_plan_rules(
    store: DefaultQueryPlanRuleStore,
    query: DefaultQueryPlanRuleQuery,
) -> list[DefaultQueryPlanRule]:
    return query.apply(store.list())


class DefaultQueryPlanRuleStep(Protocol):
    """One step of the default query plan rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryPlanRule, value: float) -> float: ...


@dataclass
class FlaggedDefaultQueryPlanRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultQueryPlanRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultQueryPlanRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQueryPlanRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultQueryPlanRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQueryPlanRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultQueryPlanRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQueryPlanRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultQueryPlanRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQueryPlanRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultQueryPlanRuleEngine:
    """Runs the default query plan rule steps in order and keeps a trace of each."""

    steps: list[DefaultQueryPlanRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultQueryPlanRule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQueryPlanRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_query_plan_rule_engine(flags: Registry) -> DefaultQueryPlanRuleEngine:
    return DefaultQueryPlanRuleEngine(
        steps=[FlaggedDefaultQueryPlanRuleAdjuster(flags=flags, flag="default-query-plan-rule-rolling", percent=5.6), MinimumDefaultQueryPlanRuleAdjuster(minimum=18.1), RoundingDefaultQueryPlanRuleAdjuster(step=5.0), PercentDefaultQueryPlanRuleAdjuster(percent=5.2), TieredDefaultQueryPlanRuleAdjuster(bounds=[1915.0, 2058.0, 3339.0, 6927.0], rates=[1.16, 0.97, 1.02, 1.09])],
        trace=[],
        floor=3.9,
        ceiling=48990.9,
    )


@dataclass
class DefaultQueryPlanRuleView:
    """How screens and exports show a default query plan rule."""

    code_text: str
    name_text: str
    updated_at: str
    column_text: str
    attempts: str
    feature_name: str
    description: str
    bytes_scanned: str
    discount: str
    status_label: str


def to_default_query_plan_rule_view(item: DefaultQueryPlanRule) -> DefaultQueryPlanRuleView:
    return DefaultQueryPlanRuleView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        updated_at=str(item.updated_at),
        column_text=truncate(item.column, 120),
        attempts=str(item.attempts),
        feature_name=item.feature_name,
        description=truncate(item.description, 40),
        bytes_scanned=str(item.bytes_scanned),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_plan_rule_views(items: list[DefaultQueryPlanRule]) -> list[DefaultQueryPlanRuleView]:
    views: list[DefaultQueryPlanRuleView] = []
    for item in items:
        views.append(to_default_query_plan_rule_view(item))
    return views


def sum_default_query_plan_rule_view(view: DefaultQueryPlanRuleView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_attempts = int(view.attempts)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_updated_at) + float(parsed_attempts) + float(parsed_bytes_scanned)


@dataclass
class DefaultQueryPlanRuleReport:
    """Totals of default query plan rules by name."""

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


def build_default_query_plan_rule_report(
    title: str,
    items: list[DefaultQueryPlanRule],
    clock: Clock,
) -> DefaultQueryPlanRuleReport:
    groups: dict[str, list[DefaultQueryPlanRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQueryPlanRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return DefaultQueryPlanRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultQueryPlanRuleService:
    """Moves default query plan rules through their life cycle and keeps a journal of what it did."""

    store: DefaultQueryPlanRuleStore
    validator: DefaultQueryPlanRuleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultQueryPlanRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query plan rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultQueryPlanRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query plan rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultQueryPlanRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default query plan rule {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_query_plan_rule_service(
    store: DefaultQueryPlanRuleStore,
    clock: Clock,
    flags: Registry,
) -> DefaultQueryPlanRuleService:
    return DefaultQueryPlanRuleService(
        store=store,
        validator=default_default_query_plan_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_default_query_plan_rule_engine(flags),
    )


def classify_default_query_plan_rule(score: float) -> str:
    """Names the band a default query plan rule score falls in."""
    if score < 67.1:
        return "minimal"
    if score < 69.0:
        return "critical"
    if score < 89.0:
        return "elevated"
    return "ok"


def default_query_plan_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def default_query_plan_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48879.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48879.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_query_plan_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-query-plan-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
