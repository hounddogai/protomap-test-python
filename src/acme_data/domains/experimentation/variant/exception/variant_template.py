"""Variant templates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class VariantTemplateStatus(StrEnum):
    """Where a variant template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantTemplate:
    """The record of a variant template and its current status."""

    code: str
    title: str
    weight: float
    discount: float
    external_ref: str
    window_days: int
    dataset_id: str
    batch_size: int
    notes: str
    attempts: int
    timezone: str
    status: VariantTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantTemplateStatus) -> bool:
        match self.status:
            case VariantTemplateStatus.PLANNED:
                return next_ == VariantTemplateStatus.CANCELLED
            case VariantTemplateStatus.SCHEDULED:
                match next_:
                    case VariantTemplateStatus.IN_PROGRESS | VariantTemplateStatus.COMPLETED:
                        return True
                return False
            case VariantTemplateStatus.IN_PROGRESS:
                match next_:
                    case VariantTemplateStatus.COMPLETED:
                        return True
                return False
            case VariantTemplateStatus.COMPLETED:
                return next_ == VariantTemplateStatus.CANCELLED
        return False

    def move_to(self, next_: VariantTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.attempts) * float(self.window_days), 2)

    def copy(self) -> VariantTemplate:
        return VariantTemplate(
            code=self.code,
            title=self.title,
            weight=self.weight,
            discount=self.discount,
            external_ref=self.external_ref,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            notes=self.notes,
            attempts=self.attempts,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_variant_template(code: str, title: str) -> VariantTemplate:
    """Starts a variant template in status planned."""
    return VariantTemplate(
        code=code,
        title=title,
        weight=0.0,
        discount=0.0,
        external_ref="",
        window_days=0,
        dataset_id="",
        batch_size=0,
        notes="",
        attempts=0,
        timezone="",
        status=VariantTemplateStatus.PLANNED,
    )


class VariantTemplateRule(Protocol):
    """A rule a variant template must pass. Check returns its problems, or none."""

    def check(self, item: VariantTemplate) -> list[str]: ...


@dataclass
class VariantTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: VariantTemplate) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantTemplateBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: VariantTemplate) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantTemplateCodeLengthRule:
    max_length: int

    def check(self, item: VariantTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantTemplateRequiredExternalRefRule:
    message: str

    def check(self, item: VariantTemplate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantTemplateExternalRefLengthRule:
    max_length: int

    def check(self, item: VariantTemplate) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantTemplateRequiredDatasetIdRule:
    message: str

    def check(self, item: VariantTemplate) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantTemplateValidator:
    """Runs every rule of a variant template."""

    rules: list[VariantTemplateRule]

    def validate(self, item: VariantTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_template_validator() -> VariantTemplateValidator:
    return VariantTemplateValidator(
        rules=[VariantTemplateWeightRangeRule(min=8.8, max=3438.1), VariantTemplateBatchSizeRangeRule(min=16, max=255), VariantTemplateCodeLengthRule(max_length=64), VariantTemplateRequiredExternalRefRule(message="variant template needs an entry"), VariantTemplateExternalRefLengthRule(max_length=3600), VariantTemplateRequiredDatasetIdRule(message="variant template needs an entry")],
    )


class VariantTemplateStore(Protocol):
    """Keeps variant templates by code."""

    def find(self, code: str) -> VariantTemplate | None: ...

    def save(self, item: VariantTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantTemplate]: ...


@dataclass
class MemoryVariantTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantTemplate]
    order: list[str]

    def find(self, code: str) -> VariantTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantTemplate) -> None:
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

    def list(self) -> list[VariantTemplate]:
        out: list[VariantTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_template_store() -> VariantTemplateStore:
    return MemoryVariantTemplateStore(items={}, order=[])


@dataclass
class CachedVariantTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantTemplateStore
    entries: dict[str, VariantTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantTemplate]:
        return self.inner.list()


def new_cached_variant_template_store(
    inner: MemoryVariantTemplateStore,
    ttl: int,
    clock: Clock,
) -> VariantTemplateStore:
    return CachedVariantTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantTemplateQuery:
    """Selects variant templates. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantTemplate]) -> list[VariantTemplate]:
        matched: list[VariantTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_templates(store: VariantTemplateStore, query: VariantTemplateQuery) -> list[VariantTemplate]:
    return query.apply(store.list())


class VariantTemplateModifier(Protocol):
    """One step of the variant template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantTemplate, value: float) -> float: ...


@dataclass
class RoundingVariantTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredVariantTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapVariantTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class VariantTemplateBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: VariantTemplate, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TitleVariantTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: VariantTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantTemplateEngine:
    """Runs the variant template steps in order and keeps a trace of each."""

    steps: list[VariantTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantTemplate) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_template_engine() -> VariantTemplateEngine:
    return VariantTemplateEngine(
        steps=[RoundingVariantTemplateAdjuster(step=0.25), TieredVariantTemplateAdjuster(bounds=[6829.0, 9269.0], rates=[0.8, 1.18]), CapVariantTemplateAdjuster(cap=2903.0), VariantTemplateBatchSizeOffsetAdjuster(weight=1.91), TitleVariantTemplateAdjuster(factors={"online": 0.93})],
        trace=[],
        floor=4.6,
        ceiling=75089.9,
    )


@dataclass
class VariantTemplateView:
    """How screens and exports show a variant template."""

    code: str
    title: str
    weight: str
    discount_text: str
    external_ref: str
    window_days: str
    dataset_id: str
    batch_size_text: str
    notes: str
    attempts: str
    timezone: str
    status_label: str


def to_variant_template_view(item: VariantTemplate) -> VariantTemplateView:
    return VariantTemplateView(
        code=truncate(item.code, 120),
        title=item.title,
        weight=format(item.weight, ".2f"),
        discount_text=format(item.discount, ".2f"),
        external_ref=item.external_ref,
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        batch_size_text=str(item.batch_size),
        notes=item.notes,
        attempts=str(item.attempts),
        timezone=truncate(item.timezone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_variant_template_views(items: list[VariantTemplate]) -> list[VariantTemplateView]:
    views: list[VariantTemplateView] = []
    for item in items:
        views.append(to_variant_template_view(item))
    return views


def sum_variant_template_view(view: VariantTemplateView) -> float:
    parsed_weight = float(view.weight)
    parsed_discount = float(view.discount_text)
    parsed_window_days = int(view.window_days)
    return parsed_weight + parsed_discount + float(parsed_window_days)


@dataclass
class VariantTemplateCoordinator:
    """Moves variant templates through their life cycle and keeps a journal of what it did."""

    store: VariantTemplateStore
    validator: VariantTemplateValidator
    clock: Clock
    journal: list[str]
    engine: VariantTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant template {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant template {code} not found")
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


def new_variant_template_coordinator(store: VariantTemplateStore, clock: Clock) -> VariantTemplateCoordinator:
    return VariantTemplateCoordinator(
        store=store,
        validator=default_variant_template_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_template_engine(),
    )


def probe_variant_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def variant_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
