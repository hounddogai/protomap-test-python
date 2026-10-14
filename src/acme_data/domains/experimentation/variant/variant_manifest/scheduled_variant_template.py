"""Scheduled variant templates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledVariantTemplateStatus(StrEnum):
    """Where a scheduled variant template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledVariantTemplate:
    """The record of a scheduled variant template and its current status."""

    code: str
    label: str
    watermark: int
    name: str
    quantity: int
    window_days: int
    attributes: dict[str, str]
    bytes_scanned: int
    reviewer: str
    description: str
    drift: float
    status: ScheduledVariantTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledVariantTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledVariantTemplateStatus) -> bool:
        match self.status:
            case ScheduledVariantTemplateStatus.CREATED:
                match next_:
                    case ScheduledVariantTemplateStatus.PUBLISHED:
                        return True
                return False
            case ScheduledVariantTemplateStatus.VALIDATED:
                return next_ == ScheduledVariantTemplateStatus.RETIRED
            case ScheduledVariantTemplateStatus.PUBLISHED:
                match next_:
                    case ScheduledVariantTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledVariantTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled variant template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.quantity), 2)

    def copy(self) -> ScheduledVariantTemplate:
        return ScheduledVariantTemplate(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            name=self.name,
            quantity=self.quantity,
            window_days=self.window_days,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            reviewer=self.reviewer,
            description=self.description,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_variant_template(code: str, label: str) -> ScheduledVariantTemplate:
    """Starts a scheduled variant template in status created."""
    return ScheduledVariantTemplate(
        code=code,
        label=label,
        watermark=0,
        name="",
        quantity=0,
        window_days=0,
        attributes={},
        bytes_scanned=0,
        reviewer="",
        description="",
        drift=0.0,
        status=ScheduledVariantTemplateStatus.CREATED,
    )


class ScheduledVariantTemplateRule(Protocol):
    """A rule a scheduled variant template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledVariantTemplate) -> list[str]: ...


@dataclass
class ScheduledVariantTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledVariantTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledVariantTemplateRequiredCodeRule:
    message: str

    def check(self, item: ScheduledVariantTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledVariantTemplateNameLengthRule:
    max_length: int

    def check(self, item: ScheduledVariantTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledVariantTemplateWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledVariantTemplate) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledVariantTemplateValidator:
    """Runs every rule of a scheduled variant template."""

    rules: list[ScheduledVariantTemplateRule]

    def validate(self, item: ScheduledVariantTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledVariantTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledVariantTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_variant_template_validator() -> ScheduledVariantTemplateValidator:
    return ScheduledVariantTemplateValidator(
        rules=[ScheduledVariantTemplateCodeLengthRule(max_length=64), ScheduledVariantTemplateRequiredCodeRule(message="scheduled variant template needs a value"), ScheduledVariantTemplateNameLengthRule(max_length=64), ScheduledVariantTemplateWindowDaysRangeRule(min=3600, max=86400)],
    )


class ScheduledVariantTemplateStore(Protocol):
    """Keeps scheduled variant templates by code."""

    def find(self, code: str) -> ScheduledVariantTemplate | None: ...

    def save(self, item: ScheduledVariantTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledVariantTemplate]: ...


@dataclass
class MemoryScheduledVariantTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledVariantTemplate]
    order: list[str]

    def find(self, code: str) -> ScheduledVariantTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledVariantTemplate) -> None:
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

    def list(self) -> list[ScheduledVariantTemplate]:
        out: list[ScheduledVariantTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_variant_template_store() -> ScheduledVariantTemplateStore:
    return MemoryScheduledVariantTemplateStore(items={}, order=[])


@dataclass
class CachedScheduledVariantTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledVariantTemplateStore
    entries: dict[str, ScheduledVariantTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledVariantTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledVariantTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledVariantTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledVariantTemplate]:
        return self.inner.list()


def new_cached_scheduled_variant_template_store(
    inner: MemoryScheduledVariantTemplateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledVariantTemplateStore:
    return CachedScheduledVariantTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledVariantTemplateQuery:
    """Selects scheduled variant templates. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledVariantTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledVariantTemplate]) -> list[ScheduledVariantTemplate]:
        matched: list[ScheduledVariantTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_variant_templates(
    store: ScheduledVariantTemplateStore,
    query: ScheduledVariantTemplateQuery,
) -> list[ScheduledVariantTemplate]:
    return query.apply(store.list())


class ScheduledVariantTemplateAdjuster(Protocol):
    """One step of the scheduled variant template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float: ...


@dataclass
class RoundingScheduledVariantTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelScheduledVariantTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledVariantTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledVariantTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledVariantTemplateWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TieredScheduledVariantTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledVariantTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledVariantTemplateEngine:
    """Runs the scheduled variant template steps in order and keeps a trace of each."""

    steps: list[ScheduledVariantTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledVariantTemplate) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ScheduledVariantTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_variant_template_engine(flags: Registry) -> ScheduledVariantTemplateEngine:
    return ScheduledVariantTemplateEngine(
        steps=[RoundingScheduledVariantTemplateAdjuster(step=0.25), LabelScheduledVariantTemplateAdjuster(factors={"central": 1.18, "south": 0.81, "east": 1.01}), FlaggedScheduledVariantTemplateAdjuster(flags=flags, flag="scheduled-variant-template-regional", percent=-3.2), MinimumScheduledVariantTemplateAdjuster(minimum=8.9), ScheduledVariantTemplateWatermarkOffsetAdjuster(weight=0.61), TieredScheduledVariantTemplateAdjuster(bounds=[15.0, 914.0, 8983.0, 9865.0], rates=[1.14, 1.02, 0.93, 0.91])],
        trace=[],
        floor=0.2,
        ceiling=70175.0,
    )


def probe_scheduled_variant_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-variant-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_variant_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18157.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18157.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_variant_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def scheduled_variant_template_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
