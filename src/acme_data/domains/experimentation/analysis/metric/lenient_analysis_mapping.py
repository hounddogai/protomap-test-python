"""Lenient analysis mappings: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.mapping.default_metric_record import DefaultMetricRecord
from acme_data.domains.experimentation.metric.mapping.metric_plan import classify_metric_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LenientAnalysisMappingStatus(StrEnum):
    """Where a lenient analysis mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientAnalysisMapping:
    """One lenient analysis mapping, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    notes: str
    capacity: int
    schema_version: int
    tags: list[str]
    feature_name: str
    threshold: float
    score: float
    sequence: int
    status: LenientAnalysisMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAnalysisMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientAnalysisMappingStatus) -> bool:
        match self.status:
            case LenientAnalysisMappingStatus.NEW:
                return next_ == LenientAnalysisMappingStatus.QUEUED
            case LenientAnalysisMappingStatus.QUEUED:
                match next_:
                    case LenientAnalysisMappingStatus.RUNNING | LenientAnalysisMappingStatus.FAILED:
                        return True
                return False
            case LenientAnalysisMappingStatus.RUNNING:
                return next_ == LenientAnalysisMappingStatus.DONE or next_ == LenientAnalysisMappingStatus.FAILED
            case LenientAnalysisMappingStatus.DONE:
                return next_ == LenientAnalysisMappingStatus.FAILED
        return False

    def move_to(self, next_: LenientAnalysisMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient analysis mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.capacity) * self.threshold, 2)

    def copy(self) -> LenientAnalysisMapping:
        return LenientAnalysisMapping(
            code=self.code,
            name=self.name,
            version=self.version,
            notes=self.notes,
            capacity=self.capacity,
            schema_version=self.schema_version,
            tags=self.tags,
            feature_name=self.feature_name,
            threshold=self.threshold,
            score=self.score,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_analysis_mapping(code: str, name: str) -> LenientAnalysisMapping:
    """Starts a lenient analysis mapping in status new."""
    return LenientAnalysisMapping(
        code=code,
        name=name,
        version=0,
        notes="",
        capacity=0,
        schema_version=0,
        tags=[],
        feature_name="",
        threshold=0.0,
        score=0.0,
        sequence=0,
        status=LenientAnalysisMappingStatus.NEW,
    )


class LenientAnalysisMappingRule(Protocol):
    """A rule a lenient analysis mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientAnalysisMapping) -> list[str]: ...


@dataclass
class LenientAnalysisMappingThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LenientAnalysisMapping) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class LenientAnalysisMappingNameLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisMappingRequiredNameRule:
    message: str

    def check(self, item: LenientAnalysisMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAnalysisMappingSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientAnalysisMapping) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAnalysisMappingFeatureNameLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisMapping) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisMappingNotesLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisMapping) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisMappingValidator:
    """Runs every rule of a lenient analysis mapping."""

    rules: list[LenientAnalysisMappingRule]

    def validate(self, item: LenientAnalysisMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientAnalysisMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAnalysisMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_analysis_mapping_validator() -> LenientAnalysisMappingValidator:
    return LenientAnalysisMappingValidator(
        rules=[LenientAnalysisMappingThresholdRangeRule(min=0.1, max=1883.4), LenientAnalysisMappingNameLengthRule(max_length=120), LenientAnalysisMappingRequiredNameRule(message="lenient analysis mapping needs a value"), LenientAnalysisMappingSchemaVersionRangeRule(min=16, max=32), LenientAnalysisMappingFeatureNameLengthRule(max_length=120), LenientAnalysisMappingNotesLengthRule(max_length=80)],
    )


class LenientAnalysisMappingStore(Protocol):
    """Keeps lenient analysis mappings by code."""

    def find(self, code: str) -> LenientAnalysisMapping | None: ...

    def save(self, item: LenientAnalysisMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAnalysisMapping]: ...


@dataclass
class MemoryLenientAnalysisMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAnalysisMapping]
    order: list[str]

    def find(self, code: str) -> LenientAnalysisMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAnalysisMapping) -> None:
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

    def list(self) -> list[LenientAnalysisMapping]:
        out: list[LenientAnalysisMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_analysis_mapping_store() -> LenientAnalysisMappingStore:
    return MemoryLenientAnalysisMappingStore(items={}, order=[])


@dataclass
class CachedLenientAnalysisMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAnalysisMappingStore
    entries: dict[str, LenientAnalysisMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAnalysisMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAnalysisMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAnalysisMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAnalysisMapping]:
        return self.inner.list()


def new_cached_lenient_analysis_mapping_store(
    inner: MemoryLenientAnalysisMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientAnalysisMappingStore:
    return CachedLenientAnalysisMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAnalysisMappingQuery:
    """Selects lenient analysis mappings. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAnalysisMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAnalysisMapping]) -> list[LenientAnalysisMapping]:
        matched: list[LenientAnalysisMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_analysis_mappings(
    store: LenientAnalysisMappingStore,
    query: LenientAnalysisMappingQuery,
) -> list[LenientAnalysisMapping]:
    return query.apply(store.list())


class LenientAnalysisMappingModifier(Protocol):
    """One step of the lenient analysis mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float: ...


@dataclass
class NameLenientAnalysisMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientAnalysisMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLenientAnalysisMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientAnalysisMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientAnalysisMappingScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedLenientAnalysisMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAnalysisMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientAnalysisMappingEngine:
    """Runs the lenient analysis mapping steps in order and keeps a trace of each."""

    steps: list[LenientAnalysisMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientAnalysisMapping) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientAnalysisMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_analysis_mapping_engine(flags: Registry) -> LenientAnalysisMappingEngine:
    return LenientAnalysisMappingEngine(
        steps=[NameLenientAnalysisMappingAdjuster(factors={"east": 0.93}), MinimumLenientAnalysisMappingAdjuster(minimum=49.7), PercentLenientAnalysisMappingAdjuster(percent=-12.3), RoundingLenientAnalysisMappingAdjuster(step=1.0), LenientAnalysisMappingScoreOffsetAdjuster(weight=0.91), FlaggedLenientAnalysisMappingAdjuster(flags=flags, flag="lenient-analysis-mapping-batched", percent=-3.3)],
        trace=[],
        floor=0.9,
        ceiling=97436.5,
    )


@dataclass
class LenientAnalysisMappingView:
    """How screens and exports show a lenient analysis mapping."""

    code: str
    name: str
    version: str
    notes_text: str
    capacity: str
    schema_version: str
    feature_name_text: str
    threshold: str
    score: str
    sequence: str
    status_label: str


def to_lenient_analysis_mapping_view(item: LenientAnalysisMapping) -> LenientAnalysisMappingView:
    return LenientAnalysisMappingView(
        code=item.code,
        name=truncate(item.name, 40),
        version=str(item.version),
        notes_text=item.notes,
        capacity=str(item.capacity),
        schema_version=str(item.schema_version),
        feature_name_text=truncate(item.feature_name, 120),
        threshold=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_analysis_mapping_views(items: list[LenientAnalysisMapping]) -> list[LenientAnalysisMappingView]:
    views: list[LenientAnalysisMappingView] = []
    for item in items:
        views.append(to_lenient_analysis_mapping_view(item))
    return views


def sum_lenient_analysis_mapping_view(view: LenientAnalysisMappingView) -> float:
    parsed_version = int(view.version)
    parsed_capacity = int(view.capacity)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_version) + float(parsed_capacity) + float(parsed_schema_version)


@dataclass
class LenientAnalysisMappingManager:
    """Moves lenient analysis mappings through their life cycle and keeps a journal of what it did."""

    store: LenientAnalysisMappingStore
    validator: LenientAnalysisMappingValidator
    clock: Clock
    journal: list[str]
    engine: LenientAnalysisMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient analysis mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAnalysisMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient analysis mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAnalysisMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient analysis mapping {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_analysis_mapping_manager(
    store: LenientAnalysisMappingStore,
    clock: Clock,
    flags: Registry,
) -> LenientAnalysisMappingManager:
    return LenientAnalysisMappingManager(
        store=store,
        validator=default_lenient_analysis_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_analysis_mapping_engine(flags),
    )


def classify_lenient_analysis_mapping(score: float) -> str:
    """Names the band a lenient analysis mapping score falls in."""
    if score < 7.3:
        return "ok"
    if score < 20.8:
        return "medium"
    if score < 98.5:
        return "low"
    return "watch"


def lenient_analysis_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def lenient_analysis_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21411.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21411.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_analysis_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_metric_records_for_mapping(items: list[DefaultMetricRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_lenient_analysis_mappings_from_record(items: list[DefaultMetricRecord]) -> list[LenientAnalysisMapping]:
    out: list[LenientAnalysisMapping] = []
    for item in items:
        derived = new_lenient_analysis_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_lenient_analysis_mapping(item: LenientAnalysisMapping) -> str:
    return classify_metric_plan(item.effective_exposure())
