"""Throttle templates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleTemplateStatus(StrEnum):
    """Where a throttle template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ThrottleTemplate:
    """The record of a throttle template and its current status."""

    code: str
    title: str
    feature_name: str
    quantity: int
    country: str
    null_ratio: float
    attributes: dict[str, str]
    status: ThrottleTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ThrottleTemplateStatus) -> bool:
        match self.status:
            case ThrottleTemplateStatus.IDLE:
                return next_ == ThrottleTemplateStatus.READY or next_ == ThrottleTemplateStatus.DRAINING
            case ThrottleTemplateStatus.WARMING:
                match next_:
                    case ThrottleTemplateStatus.READY | ThrottleTemplateStatus.DRAINING:
                        return True
                return False
            case ThrottleTemplateStatus.READY:
                return next_ == ThrottleTemplateStatus.DRAINING or next_ == ThrottleTemplateStatus.STOPPED
            case ThrottleTemplateStatus.DRAINING:
                return next_ == ThrottleTemplateStatus.STOPPED
        return False

    def move_to(self, next_: ThrottleTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio - float(self.quantity), 2)

    def copy(self) -> ThrottleTemplate:
        return ThrottleTemplate(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            quantity=self.quantity,
            country=self.country,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_throttle_template(code: str, title: str) -> ThrottleTemplate:
    """Starts a throttle template in status idle."""
    return ThrottleTemplate(
        code=code,
        title=title,
        feature_name="",
        quantity=0,
        country="",
        null_ratio=0.0,
        attributes={},
        status=ThrottleTemplateStatus.IDLE,
    )


class ThrottleTemplateRule(Protocol):
    """A rule a throttle template must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleTemplate) -> list[str]: ...


@dataclass
class ThrottleTemplateRequiredFeatureNameRule:
    message: str

    def check(self, item: ThrottleTemplate) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleTemplateNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleTemplate) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleTemplateTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleTemplateValidator:
    """Runs every rule of a throttle template."""

    rules: list[ThrottleTemplateRule]

    def validate(self, item: ThrottleTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_template_validator() -> ThrottleTemplateValidator:
    return ThrottleTemplateValidator(
        rules=[ThrottleTemplateRequiredFeatureNameRule(message="throttle template needs this field"), ThrottleTemplateNullRatioRangeRule(min=0.5, max=525.2), ThrottleTemplateTitleLengthRule(max_length=255)],
    )


class ThrottleTemplateStore(Protocol):
    """Keeps throttle templates by code."""

    def find(self, code: str) -> ThrottleTemplate | None: ...

    def save(self, item: ThrottleTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleTemplate]: ...


@dataclass
class MemoryThrottleTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleTemplate]
    order: list[str]

    def find(self, code: str) -> ThrottleTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleTemplate) -> None:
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

    def list(self) -> list[ThrottleTemplate]:
        out: list[ThrottleTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_template_store() -> ThrottleTemplateStore:
    return MemoryThrottleTemplateStore(items={}, order=[])


@dataclass
class CachedThrottleTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleTemplateStore
    entries: dict[str, ThrottleTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleTemplate]:
        return self.inner.list()


def new_cached_throttle_template_store(
    inner: MemoryThrottleTemplateStore,
    ttl: int,
    clock: Clock,
) -> ThrottleTemplateStore:
    return CachedThrottleTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleTemplateQuery:
    """Selects throttle templates. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleTemplate]) -> list[ThrottleTemplate]:
        matched: list[ThrottleTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_templates(store: ThrottleTemplateStore, query: ThrottleTemplateQuery) -> list[ThrottleTemplate]:
    return query.apply(store.list())


class ThrottleTemplateStep(Protocol):
    """One step of the throttle template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleTemplate, value: float) -> float: ...


@dataclass
class PercentThrottleTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredThrottleTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumThrottleTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingThrottleTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryThrottleTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ThrottleTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleTemplateEngine:
    """Runs the throttle template steps in order and keeps a trace of each."""

    steps: list[ThrottleTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ThrottleTemplate) -> float:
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

    def evaluate_all(self, items: list[ThrottleTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_throttle_template_engine() -> ThrottleTemplateEngine:
    return ThrottleTemplateEngine(
        steps=[PercentThrottleTemplateAdjuster(percent=16.2), TieredThrottleTemplateAdjuster(bounds=[849.0, 1716.0, 5549.0, 7392.0], rates=[0.83, 0.98, 0.91, 1.03]), MinimumThrottleTemplateAdjuster(minimum=26.9), RoundingThrottleTemplateAdjuster(step=0.1), CountryThrottleTemplateAdjuster(factors={"south": 1.3, "north": 1.29, "central": 0.9})],
        trace=[],
        floor=0.4,
        ceiling=81750.4,
    )


def throttle_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_throttle_template_code(code: str) -> str:
    """Puts a throttle template code in its canonical TT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TT-"):
        return clean
    return f"TT-{clean.replace(' ', '-')}"


def probe_throttle_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_throttle_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
