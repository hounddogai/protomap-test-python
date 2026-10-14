"""Seasonal topic plans: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalTopicPlanStatus(StrEnum):
    """Where a seasonal topic plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalTopicPlan:
    """A seasonal topic plan as the topic team keeps it."""

    code: str
    label: str
    ceiling: float
    currency: str
    attempts: int
    approved: bool
    weight: float
    visible: bool
    floor_value: float
    created_at: int
    feature_name: str
    status: SeasonalTopicPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTopicPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTopicPlanStatus) -> bool:
        match self.status:
            case SeasonalTopicPlanStatus.OPEN:
                return next_ == SeasonalTopicPlanStatus.RESOLVED
            case SeasonalTopicPlanStatus.IN_REVIEW:
                return next_ == SeasonalTopicPlanStatus.RESOLVED
            case SeasonalTopicPlanStatus.RESOLVED:
                return next_ == SeasonalTopicPlanStatus.ARCHIVED
            case SeasonalTopicPlanStatus.REOPENED:
                match next_:
                    case SeasonalTopicPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalTopicPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal topic plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.floor_value - float(self.attempts), 2)

    def copy(self) -> SeasonalTopicPlan:
        return SeasonalTopicPlan(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            currency=self.currency,
            attempts=self.attempts,
            approved=self.approved,
            weight=self.weight,
            visible=self.visible,
            floor_value=self.floor_value,
            created_at=self.created_at,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_topic_plan(code: str, label: str) -> SeasonalTopicPlan:
    """Starts a seasonal topic plan in status open."""
    return SeasonalTopicPlan(
        code=code,
        label=label,
        ceiling=0.0,
        currency="",
        attempts=0,
        approved=False,
        weight=0.0,
        visible=False,
        floor_value=0.0,
        created_at=0,
        feature_name="",
        status=SeasonalTopicPlanStatus.OPEN,
    )


class SeasonalTopicPlanRule(Protocol):
    """A rule a seasonal topic plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalTopicPlan) -> list[str]: ...


@dataclass
class SeasonalTopicPlanCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalTopicPlan) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTopicPlanFeatureNameLengthRule:
    max_length: int

    def check(self, item: SeasonalTopicPlan) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalTopicPlanRequiredFeatureNameRule:
    message: str

    def check(self, item: SeasonalTopicPlan) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalTopicPlanFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalTopicPlan) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class SeasonalTopicPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalTopicPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class SeasonalTopicPlanValidator:
    """Runs every rule of a seasonal topic plan."""

    rules: list[SeasonalTopicPlanRule]

    def validate(self, item: SeasonalTopicPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalTopicPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalTopicPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_topic_plan_validator() -> SeasonalTopicPlanValidator:
    return SeasonalTopicPlanValidator(
        rules=[SeasonalTopicPlanCurrencyLengthRule(max_length=1000), SeasonalTopicPlanFeatureNameLengthRule(max_length=80), SeasonalTopicPlanRequiredFeatureNameRule(message="seasonal topic plan needs a value"), SeasonalTopicPlanFloorValueRangeRule(min=7.5, max=342.5), SeasonalTopicPlanAllowedCodeRule(allowed=["global", "legacy"])],
    )


class SeasonalTopicPlanStore(Protocol):
    """Keeps seasonal topic plans by code."""

    def find(self, code: str) -> SeasonalTopicPlan | None: ...

    def save(self, item: SeasonalTopicPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTopicPlan]: ...


@dataclass
class MemorySeasonalTopicPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTopicPlan]
    order: list[str]

    def find(self, code: str) -> SeasonalTopicPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTopicPlan) -> None:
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

    def list(self) -> list[SeasonalTopicPlan]:
        out: list[SeasonalTopicPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_topic_plan_store() -> SeasonalTopicPlanStore:
    return MemorySeasonalTopicPlanStore(items={}, order=[])


@dataclass
class CachedSeasonalTopicPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTopicPlanStore
    entries: dict[str, SeasonalTopicPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTopicPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTopicPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTopicPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTopicPlan]:
        return self.inner.list()


def new_cached_seasonal_topic_plan_store(
    inner: MemorySeasonalTopicPlanStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTopicPlanStore:
    return CachedSeasonalTopicPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SeasonalTopicPlanQuery:
    """Selects seasonal topic plans. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTopicPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTopicPlan]) -> list[SeasonalTopicPlan]:
        matched: list[SeasonalTopicPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_topic_plans(
    store: SeasonalTopicPlanStore,
    query: SeasonalTopicPlanQuery,
) -> list[SeasonalTopicPlan]:
    return query.apply(store.list())


class SeasonalTopicPlanFactor(Protocol):
    """One step of the seasonal topic plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalTopicPlan, value: float) -> float: ...


@dataclass
class CapSeasonalTopicPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalTopicPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalTopicPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalTopicPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalTopicPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalTopicPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSeasonalTopicPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalTopicPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalTopicPlanEngine:
    """Runs the seasonal topic plan steps in order and keeps a trace of each."""

    steps: list[SeasonalTopicPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalTopicPlan) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[SeasonalTopicPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_topic_plan_engine() -> SeasonalTopicPlanEngine:
    return SeasonalTopicPlanEngine(
        steps=[CapSeasonalTopicPlanAdjuster(cap=30459.0), MinimumSeasonalTopicPlanAdjuster(minimum=19.6), PercentSeasonalTopicPlanAdjuster(percent=-5.9), LabelSeasonalTopicPlanAdjuster(factors={"south": 1.04, "online": 1.09})],
        trace=[],
        floor=0.7,
        ceiling=6173.5,
    )


@dataclass
class SeasonalTopicPlanView:
    """How screens and exports show a seasonal topic plan."""

    code: str
    label: str
    ceiling: str
    currency_text: str
    attempts: str
    approved: str
    weight: str
    visible_text: str
    floor_value: str
    created_at: str
    feature_name_text: str
    status_label: str


def to_seasonal_topic_plan_view(item: SeasonalTopicPlan) -> SeasonalTopicPlanView:
    return SeasonalTopicPlanView(
        code=item.code,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        currency_text=item.currency,
        attempts=str(item.attempts),
        approved=f"{item.approved}",
        weight=format(item.weight, ".2f"),
        visible_text=f"{item.visible}",
        floor_value=format(item.floor_value, ".2f"),
        created_at=str(item.created_at),
        feature_name_text=truncate(item.feature_name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_topic_plan_views(items: list[SeasonalTopicPlan]) -> list[SeasonalTopicPlanView]:
    views: list[SeasonalTopicPlanView] = []
    for item in items:
        views.append(to_seasonal_topic_plan_view(item))
    return views


def sum_seasonal_topic_plan_view(view: SeasonalTopicPlanView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_attempts = int(view.attempts)
    parsed_weight = float(view.weight)
    return parsed_ceiling + float(parsed_attempts) + parsed_weight


@dataclass
class SeasonalTopicPlanReport:
    """Totals of seasonal topic plans by label."""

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


def build_seasonal_topic_plan_report(
    title: str,
    items: list[SeasonalTopicPlan],
    clock: Clock,
) -> SeasonalTopicPlanReport:
    groups: dict[str, list[SeasonalTopicPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalTopicPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return SeasonalTopicPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalTopicPlanCoordinator:
    """Moves seasonal topic plans through their life cycle and keeps a journal of what it did."""

    store: SeasonalTopicPlanStore
    validator: SeasonalTopicPlanValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalTopicPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal topic plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalTopicPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal topic plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalTopicPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal topic plan {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_topic_plan_coordinator(
    store: SeasonalTopicPlanStore,
    clock: Clock,
) -> SeasonalTopicPlanCoordinator:
    return SeasonalTopicPlanCoordinator(
        store=store,
        validator=default_seasonal_topic_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_topic_plan_engine(),
    )


def classify_seasonal_topic_plan(score: float) -> str:
    """Names the band a seasonal topic plan score falls in."""
    if score < 17.0:
        return "critical"
    if score < 76.7:
        return "high"
    return "minimal"


def normalize_seasonal_topic_plan_code(code: str) -> str:
    """Puts a seasonal topic plan code in its canonical STP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STP-"):
        return clean
    return f"STP-{clean.replace(' ', '-')}"
