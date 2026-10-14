"""Measure templates: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.checkpoint.dimension_checkpoint import DimensionCheckpoint
from acme_data.domains.semantic.dimension.checkpoint.dimension_slot import classify_dimension_slot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MeasureTemplateStatus(StrEnum):
    """Where a measure template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasureTemplate:
    """One measure template, with what the planners need to act on it."""

    code: str
    title: str
    limit: int
    segment: str
    bytes_scanned: int
    schema_version: int
    status: MeasureTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasureTemplateStatus) -> bool:
        match self.status:
            case MeasureTemplateStatus.PROPOSED:
                match next_:
                    case MeasureTemplateStatus.REJECTED:
                        return True
                return False
            case MeasureTemplateStatus.APPROVED:
                return next_ == MeasureTemplateStatus.REJECTED
            case MeasureTemplateStatus.REJECTED:
                match next_:
                    case MeasureTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.schema_version) - float(self.bytes_scanned), 2)

    def copy(self) -> MeasureTemplate:
        return MeasureTemplate(
            code=self.code,
            title=self.title,
            limit=self.limit,
            segment=self.segment,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_measure_template(code: str, title: str) -> MeasureTemplate:
    """Starts a measure template in status proposed."""
    return MeasureTemplate(
        code=code,
        title=title,
        limit=0,
        segment="",
        bytes_scanned=0,
        schema_version=0,
        status=MeasureTemplateStatus.PROPOSED,
    )


class MeasureTemplateRule(Protocol):
    """A rule a measure template must pass. Check returns its problems, or none."""

    def check(self, item: MeasureTemplate) -> list[str]: ...


@dataclass
class MeasureTemplateRequiredTitleRule:
    message: str

    def check(self, item: MeasureTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureTemplateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: MeasureTemplate) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class MeasureTemplateSegmentLengthRule:
    max_length: int

    def check(self, item: MeasureTemplate) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureTemplateRequiredSegmentRule:
    message: str

    def check(self, item: MeasureTemplate) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureTemplateValidator:
    """Runs every rule of a measure template."""

    rules: list[MeasureTemplateRule]

    def validate(self, item: MeasureTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_template_validator() -> MeasureTemplateValidator:
    return MeasureTemplateValidator(
        rules=[MeasureTemplateRequiredTitleRule(message="measure template needs an entry"), MeasureTemplateSchemaVersionRangeRule(min=3600, max=86400), MeasureTemplateAllowedCodeRule(allowed=[]), MeasureTemplateSegmentLengthRule(max_length=1000), MeasureTemplateRequiredSegmentRule(message="measure template needs this field")],
    )


class MeasureTemplateStore(Protocol):
    """Keeps measure templates by code."""

    def find(self, code: str) -> MeasureTemplate | None: ...

    def save(self, item: MeasureTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureTemplate]: ...


@dataclass
class MemoryMeasureTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureTemplate]
    order: list[str]

    def find(self, code: str) -> MeasureTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureTemplate) -> None:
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

    def list(self) -> list[MeasureTemplate]:
        out: list[MeasureTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_template_store() -> MeasureTemplateStore:
    return MemoryMeasureTemplateStore(items={}, order=[])


@dataclass
class CachedMeasureTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureTemplateStore
    entries: dict[str, MeasureTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureTemplate]:
        return self.inner.list()


def new_cached_measure_template_store(
    inner: MemoryMeasureTemplateStore,
    ttl: int,
    clock: Clock,
) -> MeasureTemplateStore:
    return CachedMeasureTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureTemplateQuery:
    """Selects measure templates. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureTemplate) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureTemplate]) -> list[MeasureTemplate]:
        matched: list[MeasureTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_templates(store: MeasureTemplateStore, query: MeasureTemplateQuery) -> list[MeasureTemplate]:
    return query.apply(store.list())


class MeasureTemplateModifier(Protocol):
    """One step of the measure template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureTemplate, value: float) -> float: ...


@dataclass
class MeasureTemplateBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: MeasureTemplate, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredMeasureTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentMeasureTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: MeasureTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentMeasureTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMeasureTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMeasureTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MeasureTemplateEngine:
    """Runs the measure template steps in order and keeps a trace of each."""

    steps: list[MeasureTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MeasureTemplate) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_measure_template_engine(flags: Registry) -> MeasureTemplateEngine:
    return MeasureTemplateEngine(
        steps=[MeasureTemplateBytesScannedOffsetAdjuster(weight=1.6), TieredMeasureTemplateAdjuster(bounds=[3332.0, 8669.0, 9265.0], rates=[1.13, 1.18, 0.82]), SegmentMeasureTemplateAdjuster(factors={"central": 0.72, "north": 1.3, "retail": 0.76}), PercentMeasureTemplateAdjuster(percent=15.0), FlaggedMeasureTemplateAdjuster(flags=flags, flag="measure-template-regional", percent=9.2), RoundingMeasureTemplateAdjuster(step=0.1)],
        trace=[],
        floor=0.4,
        ceiling=56124.9,
    )


@dataclass
class MeasureTemplateView:
    """How screens and exports show a measure template."""

    code: str
    title_text: str
    limit_text: str
    segment: str
    bytes_scanned: str
    schema_version: str
    status_label: str


def to_measure_template_view(item: MeasureTemplate) -> MeasureTemplateView:
    return MeasureTemplateView(
        code=truncate(item.code, 120),
        title_text=item.title,
        limit_text=str(item.limit),
        segment=truncate(item.segment, 120),
        bytes_scanned=str(item.bytes_scanned),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_measure_template_views(items: list[MeasureTemplate]) -> list[MeasureTemplateView]:
    views: list[MeasureTemplateView] = []
    for item in items:
        views.append(to_measure_template_view(item))
    return views


def sum_measure_template_view(view: MeasureTemplateView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_limit) + float(parsed_bytes_scanned) + float(parsed_schema_version)


@dataclass
class MeasureTemplateCoordinator:
    """Moves measure templates through their life cycle and keeps a journal of what it did."""

    store: MeasureTemplateStore
    validator: MeasureTemplateValidator
    clock: Clock
    journal: list[str]
    engine: MeasureTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure template {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure template {code} not found")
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


def new_measure_template_coordinator(
    store: MeasureTemplateStore,
    clock: Clock,
    flags: Registry,
) -> MeasureTemplateCoordinator:
    return MeasureTemplateCoordinator(
        store=store,
        validator=default_measure_template_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_template_engine(flags),
    )


def measure_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14713.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14713.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_measure_template(score: float) -> str:
    """Names the band a measure template score falls in."""
    if score < 54.7:
        return "ok"
    if score < 58.9:
        return "medium"
    return "watch"


def summarize_dimension_checkpoints_for_template(items: list[DimensionCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_measure_templates_from_checkpoint(items: list[DimensionCheckpoint]) -> list[MeasureTemplate]:
    out: list[MeasureTemplate] = []
    for item in items:
        derived = new_measure_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_measure_template(item: MeasureTemplate) -> str:
    return classify_dimension_slot(item.net_value())
