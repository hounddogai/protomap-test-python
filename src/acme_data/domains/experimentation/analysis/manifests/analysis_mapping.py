"""Analysis mappings: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.draft.experiment_rule import experiment_rule_bucket
from acme_data.domains.experimentation.experiment.draft.experiment_summary import ExperimentSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AnalysisMappingStatus(StrEnum):
    """Where a analysis mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AnalysisMapping:
    """One analysis mapping, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    dataset_id: str
    ceiling: float
    visible: bool
    summary: str
    sample_rate: float
    schema_version: int
    watermark: int
    budget: float
    status: AnalysisMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AnalysisMappingStatus) -> bool:
        match self.status:
            case AnalysisMappingStatus.PLANNED:
                return next_ == AnalysisMappingStatus.IN_PROGRESS or next_ == AnalysisMappingStatus.COMPLETED
            case AnalysisMappingStatus.SCHEDULED:
                match next_:
                    case AnalysisMappingStatus.CANCELLED:
                        return True
                return False
            case AnalysisMappingStatus.IN_PROGRESS:
                match next_:
                    case AnalysisMappingStatus.COMPLETED | AnalysisMappingStatus.CANCELLED:
                        return True
                return False
            case AnalysisMappingStatus.COMPLETED:
                match next_:
                    case AnalysisMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'analysis mapping'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.schema_version) - self.ceiling, 2)

    def copy(self) -> AnalysisMapping:
        return AnalysisMapping(
            code=self.code,
            title=self.title,
            channel=self.channel,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            visible=self.visible,
            summary=self.summary,
            sample_rate=self.sample_rate,
            schema_version=self.schema_version,
            watermark=self.watermark,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_analysis_mapping(code: str, title: str) -> AnalysisMapping:
    """Starts a analysis mapping in status planned."""
    return AnalysisMapping(
        code=code,
        title=title,
        channel="",
        dataset_id="",
        ceiling=0.0,
        visible=False,
        summary="",
        sample_rate=0.0,
        schema_version=0,
        watermark=0,
        budget=0.0,
        status=AnalysisMappingStatus.PLANNED,
    )


class AnalysisMappingRule(Protocol):
    """A rule a analysis mapping must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisMapping) -> list[str]: ...


@dataclass
class AnalysisMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AnalysisMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class AnalysisMappingRequiredTitleRule:
    message: str

    def check(self, item: AnalysisMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisMappingSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisMapping) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AnalysisMappingChannelLengthRule:
    max_length: int

    def check(self, item: AnalysisMapping) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisMappingRequiredCodeRule:
    message: str

    def check(self, item: AnalysisMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisMappingValidator:
    """Runs every rule of a analysis mapping."""

    rules: list[AnalysisMappingRule]

    def validate(self, item: AnalysisMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_mapping_validator() -> AnalysisMappingValidator:
    return AnalysisMappingValidator(
        rules=[AnalysisMappingAllowedCodeRule(allowed=["legacy", "batched"]), AnalysisMappingRequiredTitleRule(message="analysis mapping needs an entry"), AnalysisMappingSchemaVersionRangeRule(min=80, max=86400), AnalysisMappingChannelLengthRule(max_length=86400), AnalysisMappingRequiredCodeRule(message="analysis mapping needs a value")],
    )


class AnalysisMappingStore(Protocol):
    """Keeps analysis mappings by code."""

    def find(self, code: str) -> AnalysisMapping | None: ...

    def save(self, item: AnalysisMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisMapping]: ...


@dataclass
class MemoryAnalysisMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisMapping]
    order: list[str]

    def find(self, code: str) -> AnalysisMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisMapping) -> None:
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

    def list(self) -> list[AnalysisMapping]:
        out: list[AnalysisMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_mapping_store() -> AnalysisMappingStore:
    return MemoryAnalysisMappingStore(items={}, order=[])


@dataclass
class CachedAnalysisMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisMappingStore
    entries: dict[str, AnalysisMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisMapping]:
        return self.inner.list()


def new_cached_analysis_mapping_store(
    inner: MemoryAnalysisMappingStore,
    ttl: int,
    clock: Clock,
) -> AnalysisMappingStore:
    return CachedAnalysisMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisMappingQuery:
    """Selects analysis mappings. Empty fields match all."""

    channel: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisMapping) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisMapping]) -> list[AnalysisMapping]:
        matched: list[AnalysisMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_mappings(store: AnalysisMappingStore, query: AnalysisMappingQuery) -> list[AnalysisMapping]:
    return query.apply(store.list())


class AnalysisMappingStep(Protocol):
    """One step of the analysis mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisMapping, value: float) -> float: ...


@dataclass
class CapAnalysisMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AnalysisMappingSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: AnalysisMapping, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class FlaggedAnalysisMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAnalysisMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAnalysisMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AnalysisMappingEngine:
    """Runs the analysis mapping steps in order and keeps a trace of each."""

    steps: list[AnalysisMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisMapping) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_mapping_engine(flags: Registry) -> AnalysisMappingEngine:
    return AnalysisMappingEngine(
        steps=[CapAnalysisMappingAdjuster(cap=9085.0), AnalysisMappingSampleRateOffsetAdjuster(weight=1.29), FlaggedAnalysisMappingAdjuster(flags=flags, flag="analysis-mapping-manual", percent=-0.6), MinimumAnalysisMappingAdjuster(minimum=41.0), PercentAnalysisMappingAdjuster(percent=9.7), RoundingAnalysisMappingAdjuster(step=1.0)],
        trace=[],
        floor=0.9,
        ceiling=92459.6,
    )


@dataclass
class AnalysisMappingWorkflow:
    """Moves analysis mappings through their life cycle and keeps a journal of what it did."""

    store: AnalysisMappingStore
    validator: AnalysisMappingValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis mapping {code} not found")
        result = self.engine.run(item)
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


def new_analysis_mapping_workflow(
    store: AnalysisMappingStore,
    clock: Clock,
    flags: Registry,
) -> AnalysisMappingWorkflow:
    return AnalysisMappingWorkflow(
        store=store,
        validator=default_analysis_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_mapping_engine(flags),
    )


def analysis_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_analysis_mapping_code(code: str) -> str:
    """Puts a analysis mapping code in its canonical AM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AM-"):
        return clean
    return f"AM-{clean.replace(' ', '-')}"


def summarize_experiment_summaries_for_mapping(items: list[ExperimentSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_analysis_mappings_from_summary(items: list[ExperimentSummary]) -> list[AnalysisMapping]:
    out: list[AnalysisMapping] = []
    for item in items:
        derived = new_analysis_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_analysis_mapping(item: AnalysisMapping) -> str:
    return experiment_rule_bucket(item.net_value())
