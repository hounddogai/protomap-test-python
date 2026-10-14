"""Scheduled evaluation templates: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledEvaluationTemplateStatus(StrEnum):
    """Where a scheduled evaluation template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledEvaluationTemplate:
    """A scheduled evaluation template as the evaluation team keeps it."""

    code: str
    name: str
    maximum: float
    ends_at: int
    cost: float
    minimum: float
    country: str
    updated_at: int
    status: ScheduledEvaluationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledEvaluationTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledEvaluationTemplateStatus) -> bool:
        match self.status:
            case ScheduledEvaluationTemplateStatus.IDLE:
                match next_:
                    case ScheduledEvaluationTemplateStatus.READY | ScheduledEvaluationTemplateStatus.STOPPED:
                        return True
                return False
            case ScheduledEvaluationTemplateStatus.WARMING:
                return next_ == ScheduledEvaluationTemplateStatus.STOPPED
            case ScheduledEvaluationTemplateStatus.READY:
                match next_:
                    case ScheduledEvaluationTemplateStatus.DRAINING | ScheduledEvaluationTemplateStatus.STOPPED:
                        return True
                return False
            case ScheduledEvaluationTemplateStatus.DRAINING:
                return next_ == ScheduledEvaluationTemplateStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledEvaluationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled evaluation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(float(self.updated_at) * self.minimum, 2)

    def copy(self) -> ScheduledEvaluationTemplate:
        return ScheduledEvaluationTemplate(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            ends_at=self.ends_at,
            cost=self.cost,
            minimum=self.minimum,
            country=self.country,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_evaluation_template(code: str, name: str) -> ScheduledEvaluationTemplate:
    """Starts a scheduled evaluation template in status idle."""
    return ScheduledEvaluationTemplate(
        code=code,
        name=name,
        maximum=0.0,
        ends_at=0,
        cost=0.0,
        minimum=0.0,
        country="",
        updated_at=0,
        status=ScheduledEvaluationTemplateStatus.IDLE,
    )


class ScheduledEvaluationTemplateRule(Protocol):
    """A rule a scheduled evaluation template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledEvaluationTemplate) -> list[str]: ...


@dataclass
class ScheduledEvaluationTemplateAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledEvaluationTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class ScheduledEvaluationTemplateCountryLengthRule:
    max_length: int

    def check(self, item: ScheduledEvaluationTemplate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledEvaluationTemplateRequiredCodeRule:
    message: str

    def check(self, item: ScheduledEvaluationTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationTemplateRequiredNameRule:
    message: str

    def check(self, item: ScheduledEvaluationTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledEvaluationTemplateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledEvaluationTemplate) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledEvaluationTemplateValidator:
    """Runs every rule of a scheduled evaluation template."""

    rules: list[ScheduledEvaluationTemplateRule]

    def validate(self, item: ScheduledEvaluationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledEvaluationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledEvaluationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_evaluation_template_validator() -> ScheduledEvaluationTemplateValidator:
    return ScheduledEvaluationTemplateValidator(
        rules=[ScheduledEvaluationTemplateAllowedNameRule(allowed=["rolling", "regional", "primary"]), ScheduledEvaluationTemplateCountryLengthRule(max_length=32), ScheduledEvaluationTemplateRequiredCodeRule(message="scheduled evaluation template needs an entry"), ScheduledEvaluationTemplateRequiredNameRule(message="scheduled evaluation template needs a value"), ScheduledEvaluationTemplateEndsAtRangeRule(min=80, max=255)],
    )


class ScheduledEvaluationTemplateStore(Protocol):
    """Keeps scheduled evaluation templates by code."""

    def find(self, code: str) -> ScheduledEvaluationTemplate | None: ...

    def save(self, item: ScheduledEvaluationTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledEvaluationTemplate]: ...


@dataclass
class MemoryScheduledEvaluationTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledEvaluationTemplate]
    order: list[str]

    def find(self, code: str) -> ScheduledEvaluationTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledEvaluationTemplate) -> None:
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

    def list(self) -> list[ScheduledEvaluationTemplate]:
        out: list[ScheduledEvaluationTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_evaluation_template_store() -> ScheduledEvaluationTemplateStore:
    return MemoryScheduledEvaluationTemplateStore(items={}, order=[])


@dataclass
class CachedScheduledEvaluationTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledEvaluationTemplateStore
    entries: dict[str, ScheduledEvaluationTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledEvaluationTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledEvaluationTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledEvaluationTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledEvaluationTemplate]:
        return self.inner.list()


def new_cached_scheduled_evaluation_template_store(
    inner: MemoryScheduledEvaluationTemplateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledEvaluationTemplateStore:
    return CachedScheduledEvaluationTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledEvaluationTemplateQuery:
    """Selects scheduled evaluation templates. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledEvaluationTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledEvaluationTemplate]) -> list[ScheduledEvaluationTemplate]:
        matched: list[ScheduledEvaluationTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_evaluation_templates(
    store: ScheduledEvaluationTemplateStore,
    query: ScheduledEvaluationTemplateQuery,
) -> list[ScheduledEvaluationTemplate]:
    return query.apply(store.list())


class ScheduledEvaluationTemplateModifier(Protocol):
    """One step of the scheduled evaluation template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float: ...


@dataclass
class PercentScheduledEvaluationTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledEvaluationTemplateUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class MinimumScheduledEvaluationTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledEvaluationTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledEvaluationTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryScheduledEvaluationTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ScheduledEvaluationTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledEvaluationTemplateEngine:
    """Runs the scheduled evaluation template steps in order and keeps a trace of each."""

    steps: list[ScheduledEvaluationTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledEvaluationTemplate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledEvaluationTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_evaluation_template_engine(flags: Registry) -> ScheduledEvaluationTemplateEngine:
    return ScheduledEvaluationTemplateEngine(
        steps=[PercentScheduledEvaluationTemplateAdjuster(percent=-19.0), ScheduledEvaluationTemplateUpdatedAtOffsetAdjuster(weight=1.9), MinimumScheduledEvaluationTemplateAdjuster(minimum=20.8), RoundingScheduledEvaluationTemplateAdjuster(step=0.25), FlaggedScheduledEvaluationTemplateAdjuster(flags=flags, flag="scheduled-evaluation-template-capped", percent=7.2), CountryScheduledEvaluationTemplateAdjuster(factors={"online": 1.19, "south": 0.81})],
        trace=[],
        floor=3.3,
        ceiling=66824.9,
    )


@dataclass
class ScheduledEvaluationTemplateView:
    """How screens and exports show a scheduled evaluation template."""

    code: str
    name_text: str
    maximum: str
    ends_at: str
    cost: str
    minimum: str
    country_text: str
    updated_at_text: str
    status_label: str


def to_scheduled_evaluation_template_view(item: ScheduledEvaluationTemplate) -> ScheduledEvaluationTemplateView:
    return ScheduledEvaluationTemplateView(
        code=item.code,
        name_text=truncate(item.name, 80),
        maximum=format(item.maximum, ".2f"),
        ends_at=str(item.ends_at),
        cost=format(item.cost, ".2f"),
        minimum=format(item.minimum, ".2f"),
        country_text=truncate(item.country, 120),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_evaluation_template_views(
    items: list[ScheduledEvaluationTemplate],
) -> list[ScheduledEvaluationTemplateView]:
    views: list[ScheduledEvaluationTemplateView] = []
    for item in items:
        views.append(to_scheduled_evaluation_template_view(item))
    return views


def sum_scheduled_evaluation_template_view(view: ScheduledEvaluationTemplateView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_ends_at = int(view.ends_at)
    parsed_cost = float(view.cost)
    return parsed_maximum + float(parsed_ends_at) + parsed_cost


@dataclass
class ScheduledEvaluationTemplateWorkflow:
    """Moves scheduled evaluation templates through their life cycle and keeps a journal of what it did."""

    store: ScheduledEvaluationTemplateStore
    validator: ScheduledEvaluationTemplateValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledEvaluationTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledEvaluationTemplateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledEvaluationTemplateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled evaluation template {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_evaluation_template_workflow(
    store: ScheduledEvaluationTemplateStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledEvaluationTemplateWorkflow:
    return ScheduledEvaluationTemplateWorkflow(
        store=store,
        validator=default_scheduled_evaluation_template_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_evaluation_template_engine(flags),
    )


def normalize_scheduled_evaluation_template_code(code: str) -> str:
    """Puts a scheduled evaluation template code in its canonical SET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SET-"):
        return clean
    return f"SET-{clean.replace(' ', '-')}"


def classify_scheduled_evaluation_template(score: float) -> str:
    """Names the band a scheduled evaluation template score falls in."""
    if score < 48.5:
        return "elevated"
    if score < 73.9:
        return "watch"
    if score < 84.7:
        return "ok"
    if score < 90.9:
        return "medium"
    return "low"


def scheduled_evaluation_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
