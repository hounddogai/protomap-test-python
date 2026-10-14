"""Default parameter templates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultParameterTemplateStatus(StrEnum):
    """Where a default parameter template is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultParameterTemplate:
    """A default parameter template as the parameter team keeps it."""

    code: str
    name: str
    discount: float
    checksum: str
    floor_value: float
    version: int
    external_ref: str
    quantity: int
    maximum: float
    reviewer: str
    status: DefaultParameterTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultParameterTemplateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultParameterTemplateStatus) -> bool:
        match self.status:
            case DefaultParameterTemplateStatus.IDLE:
                match next_:
                    case DefaultParameterTemplateStatus.READY:
                        return True
                return False
            case DefaultParameterTemplateStatus.WARMING:
                return next_ == DefaultParameterTemplateStatus.DRAINING or next_ == DefaultParameterTemplateStatus.STOPPED
            case DefaultParameterTemplateStatus.READY:
                match next_:
                    case DefaultParameterTemplateStatus.STOPPED:
                        return True
                return False
            case DefaultParameterTemplateStatus.DRAINING:
                return next_ == DefaultParameterTemplateStatus.STOPPED
        return False

    def move_to(self, next_: DefaultParameterTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default parameter template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(self.floor_value - float(self.version), 2)

    def copy(self) -> DefaultParameterTemplate:
        return DefaultParameterTemplate(
            code=self.code,
            name=self.name,
            discount=self.discount,
            checksum=self.checksum,
            floor_value=self.floor_value,
            version=self.version,
            external_ref=self.external_ref,
            quantity=self.quantity,
            maximum=self.maximum,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_parameter_template(code: str, name: str) -> DefaultParameterTemplate:
    """Starts a default parameter template in status idle."""
    return DefaultParameterTemplate(
        code=code,
        name=name,
        discount=0.0,
        checksum="",
        floor_value=0.0,
        version=0,
        external_ref="",
        quantity=0,
        maximum=0.0,
        reviewer="",
        status=DefaultParameterTemplateStatus.IDLE,
    )


class DefaultParameterTemplateRule(Protocol):
    """A rule a default parameter template must pass. Check returns its problems, or none."""

    def check(self, item: DefaultParameterTemplate) -> list[str]: ...


@dataclass
class DefaultParameterTemplateExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultParameterTemplate) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterTemplateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultParameterTemplate) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultParameterTemplateVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultParameterTemplate) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultParameterTemplateRequiredCodeRule:
    message: str

    def check(self, item: DefaultParameterTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultParameterTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class DefaultParameterTemplateValidator:
    """Runs every rule of a default parameter template."""

    rules: list[DefaultParameterTemplateRule]

    def validate(self, item: DefaultParameterTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultParameterTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultParameterTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_parameter_template_validator() -> DefaultParameterTemplateValidator:
    return DefaultParameterTemplateValidator(
        rules=[DefaultParameterTemplateExternalRefLengthRule(max_length=16), DefaultParameterTemplateQuantityRangeRule(min=32, max=1000), DefaultParameterTemplateVersionRangeRule(min=16, max=1000), DefaultParameterTemplateRequiredCodeRule(message="default parameter template needs this field"), DefaultParameterTemplateAllowedCodeRule(allowed=["manual", "scheduled"])],
    )


class DefaultParameterTemplateStore(Protocol):
    """Keeps default parameter templates by code."""

    def find(self, code: str) -> DefaultParameterTemplate | None: ...

    def save(self, item: DefaultParameterTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultParameterTemplate]: ...


@dataclass
class MemoryDefaultParameterTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultParameterTemplate]
    order: list[str]

    def find(self, code: str) -> DefaultParameterTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultParameterTemplate) -> None:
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

    def list(self) -> list[DefaultParameterTemplate]:
        out: list[DefaultParameterTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_parameter_template_store() -> DefaultParameterTemplateStore:
    return MemoryDefaultParameterTemplateStore(items={}, order=[])


@dataclass
class CachedDefaultParameterTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultParameterTemplateStore
    entries: dict[str, DefaultParameterTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultParameterTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultParameterTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultParameterTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultParameterTemplate]:
        return self.inner.list()


def new_cached_default_parameter_template_store(
    inner: MemoryDefaultParameterTemplateStore,
    ttl: int,
    clock: Clock,
) -> DefaultParameterTemplateStore:
    return CachedDefaultParameterTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultParameterTemplateQuery:
    """Selects default parameter templates. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultParameterTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultParameterTemplate]) -> list[DefaultParameterTemplate]:
        matched: list[DefaultParameterTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_parameter_templates(
    store: DefaultParameterTemplateStore,
    query: DefaultParameterTemplateQuery,
) -> list[DefaultParameterTemplate]:
    return query.apply(store.list())


class DefaultParameterTemplateAdjuster(Protocol):
    """One step of the default parameter template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultParameterTemplate, value: float) -> float: ...


@dataclass
class CapDefaultParameterTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultParameterTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDefaultParameterTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultParameterTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultParameterTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultParameterTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDefaultParameterTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultParameterTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultParameterTemplateQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: DefaultParameterTemplate, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class DefaultParameterTemplateEngine:
    """Runs the default parameter template steps in order and keeps a trace of each."""

    steps: list[DefaultParameterTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultParameterTemplate) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultParameterTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_parameter_template_engine() -> DefaultParameterTemplateEngine:
    return DefaultParameterTemplateEngine(
        steps=[CapDefaultParameterTemplateAdjuster(cap=7171.0), NameDefaultParameterTemplateAdjuster(factors={"north": 1.08, "online": 0.94}), RoundingDefaultParameterTemplateAdjuster(step=5.0), TieredDefaultParameterTemplateAdjuster(bounds=[828.0, 4931.0, 8635.0], rates=[0.81, 0.88, 0.84]), DefaultParameterTemplateQuantityOffsetAdjuster(weight=1.5)],
        trace=[],
        floor=2.1,
        ceiling=58660.9,
    )


@dataclass
class DefaultParameterTemplateView:
    """How screens and exports show a default parameter template."""

    code: str
    name: str
    discount_text: str
    checksum_text: str
    floor_value_text: str
    version_text: str
    external_ref_text: str
    quantity: str
    maximum: str
    reviewer: str
    status_label: str


def to_default_parameter_template_view(item: DefaultParameterTemplate) -> DefaultParameterTemplateView:
    return DefaultParameterTemplateView(
        code=item.code,
        name=item.name,
        discount_text=format(item.discount, ".2f"),
        checksum_text=item.checksum,
        floor_value_text=format(item.floor_value, ".2f"),
        version_text=str(item.version),
        external_ref_text=truncate(item.external_ref, 64),
        quantity=str(item.quantity),
        maximum=format(item.maximum, ".2f"),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_default_parameter_template_views(
    items: list[DefaultParameterTemplate],
) -> list[DefaultParameterTemplateView]:
    views: list[DefaultParameterTemplateView] = []
    for item in items:
        views.append(to_default_parameter_template_view(item))
    return views


def sum_default_parameter_template_view(view: DefaultParameterTemplateView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_floor_value = float(view.floor_value_text)
    parsed_version = int(view.version_text)
    return parsed_discount + parsed_floor_value + float(parsed_version)


@dataclass
class DefaultParameterTemplateWorkflow:
    """Moves default parameter templates through their life cycle and keeps a journal of what it did."""

    store: DefaultParameterTemplateStore
    validator: DefaultParameterTemplateValidator
    clock: Clock
    journal: list[str]
    engine: DefaultParameterTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter template {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultParameterTemplateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultParameterTemplateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter template {code} not found")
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


def new_default_parameter_template_workflow(
    store: DefaultParameterTemplateStore,
    clock: Clock,
) -> DefaultParameterTemplateWorkflow:
    return DefaultParameterTemplateWorkflow(
        store=store,
        validator=default_default_parameter_template_validator(),
        clock=clock,
        journal=[],
        engine=default_default_parameter_template_engine(),
    )


def default_parameter_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11866.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11866.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_parameter_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_default_parameter_template(score: float) -> str:
    """Names the band a default parameter template score falls in."""
    if score < 14.4:
        return "critical"
    if score < 23.1:
        return "watch"
    return "ok"
