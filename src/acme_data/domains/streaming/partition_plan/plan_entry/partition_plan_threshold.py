"""Partition plan thresholds: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.baseline.batched_schema_estimate import batched_schema_estimate_weight
from acme_data.domains.streaming.schema.baseline.schema_baseline import SchemaBaseline
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PartitionPlanThresholdStatus(StrEnum):
    """Where a partition plan threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanThreshold:
    """A partition plan threshold. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    attributes: dict[str, str]
    quantity: int
    external_ref: str
    revision: int
    version: int
    category: str
    partition: str
    status: PartitionPlanThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanThresholdStatus) -> bool:
        match self.status:
            case PartitionPlanThresholdStatus.NEW:
                return next_ == PartitionPlanThresholdStatus.QUEUED or next_ == PartitionPlanThresholdStatus.FAILED
            case PartitionPlanThresholdStatus.QUEUED:
                return next_ == PartitionPlanThresholdStatus.RUNNING or next_ == PartitionPlanThresholdStatus.DONE
            case PartitionPlanThresholdStatus.RUNNING:
                match next_:
                    case PartitionPlanThresholdStatus.DONE | PartitionPlanThresholdStatus.FAILED:
                        return True
                return False
            case PartitionPlanThresholdStatus.DONE:
                return next_ == PartitionPlanThresholdStatus.FAILED
        return False

    def move_to(self, next_: PartitionPlanThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.version) + float(self.revision), 2)

    def copy(self) -> PartitionPlanThreshold:
        return PartitionPlanThreshold(
            code=self.code,
            label=self.label,
            segment=self.segment,
            attributes=self.attributes,
            quantity=self.quantity,
            external_ref=self.external_ref,
            revision=self.revision,
            version=self.version,
            category=self.category,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_partition_plan_threshold(code: str, label: str) -> PartitionPlanThreshold:
    """Starts a partition plan threshold in status new."""
    return PartitionPlanThreshold(
        code=code,
        label=label,
        segment="",
        attributes={},
        quantity=0,
        external_ref="",
        revision=0,
        version=0,
        category="",
        partition="",
        status=PartitionPlanThresholdStatus.NEW,
    )


class PartitionPlanThresholdRule(Protocol):
    """A rule a partition plan threshold must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanThreshold) -> list[str]: ...


@dataclass
class PartitionPlanThresholdRequiredExternalRefRule:
    message: str

    def check(self, item: PartitionPlanThreshold) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanThresholdRequiredSegmentRule:
    message: str

    def check(self, item: PartitionPlanThreshold) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanThreshold) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanThresholdValidator:
    """Runs every rule of a partition plan threshold."""

    rules: list[PartitionPlanThresholdRule]

    def validate(self, item: PartitionPlanThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_threshold_validator() -> PartitionPlanThresholdValidator:
    return PartitionPlanThresholdValidator(
        rules=[PartitionPlanThresholdRequiredExternalRefRule(message="partition plan threshold needs an entry"), PartitionPlanThresholdRequiredSegmentRule(message="partition plan threshold needs a value"), PartitionPlanThresholdVersionRangeRule(min=3600, max=86400)],
    )


class PartitionPlanThresholdStore(Protocol):
    """Keeps partition plan thresholds by code."""

    def find(self, code: str) -> PartitionPlanThreshold | None: ...

    def save(self, item: PartitionPlanThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanThreshold]: ...


@dataclass
class MemoryPartitionPlanThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanThreshold]
    order: list[str]

    def find(self, code: str) -> PartitionPlanThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanThreshold) -> None:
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

    def list(self) -> list[PartitionPlanThreshold]:
        out: list[PartitionPlanThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_threshold_store() -> PartitionPlanThresholdStore:
    return MemoryPartitionPlanThresholdStore(items={}, order=[])


@dataclass
class CachedPartitionPlanThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanThresholdStore
    entries: dict[str, PartitionPlanThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanThreshold]:
        return self.inner.list()


def new_cached_partition_plan_threshold_store(
    inner: MemoryPartitionPlanThresholdStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanThresholdStore:
    return CachedPartitionPlanThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanThresholdQuery:
    """Selects partition plan thresholds. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanThreshold]) -> list[PartitionPlanThreshold]:
        matched: list[PartitionPlanThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_thresholds(
    store: PartitionPlanThresholdStore,
    query: PartitionPlanThresholdQuery,
) -> list[PartitionPlanThreshold]:
    return query.apply(store.list())


class PartitionPlanThresholdModifier(Protocol):
    """One step of the partition plan threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanThreshold, value: float) -> float: ...


@dataclass
class RoundingPartitionPlanThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPartitionPlanThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPartitionPlanThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPartitionPlanThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanThresholdEngine:
    """Runs the partition plan threshold steps in order and keeps a trace of each."""

    steps: list[PartitionPlanThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanThreshold) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[PartitionPlanThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_threshold_engine(flags: Registry) -> PartitionPlanThresholdEngine:
    return PartitionPlanThresholdEngine(
        steps=[RoundingPartitionPlanThresholdAdjuster(step=0.1), FlaggedPartitionPlanThresholdAdjuster(flags=flags, flag="partition-plan-threshold-capped", percent=4.6), MinimumPartitionPlanThresholdAdjuster(minimum=3.7), PercentPartitionPlanThresholdAdjuster(percent=20.7)],
        trace=[],
        floor=2.2,
        ceiling=66277.2,
    )


@dataclass
class PartitionPlanThresholdView:
    """How screens and exports show a partition plan threshold."""

    code: str
    label: str
    segment: str
    quantity: str
    external_ref_text: str
    revision_text: str
    version: str
    category: str
    partition: str
    status_label: str


def to_partition_plan_threshold_view(item: PartitionPlanThreshold) -> PartitionPlanThresholdView:
    return PartitionPlanThresholdView(
        code=truncate(item.code, 40),
        label=item.label,
        segment=truncate(item.segment, 40),
        quantity=str(item.quantity),
        external_ref_text=truncate(item.external_ref, 120),
        revision_text=str(item.revision),
        version=str(item.version),
        category=item.category,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_threshold_views(items: list[PartitionPlanThreshold]) -> list[PartitionPlanThresholdView]:
    views: list[PartitionPlanThresholdView] = []
    for item in items:
        views.append(to_partition_plan_threshold_view(item))
    return views


def sum_partition_plan_threshold_view(view: PartitionPlanThresholdView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_revision = int(view.revision_text)
    parsed_version = int(view.version)
    return float(parsed_quantity) + float(parsed_revision) + float(parsed_version)


@dataclass
class PartitionPlanThresholdReport:
    """Totals of partition plan thresholds by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_partition_plan_threshold_report(
    title: str,
    items: list[PartitionPlanThreshold],
    clock: Clock,
) -> PartitionPlanThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PartitionPlanThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_partition_plan_threshold(score: float) -> str:
    """Names the band a partition plan threshold score falls in."""
    if score < 7.8:
        return "high"
    if score < 39.3:
        return "low"
    if score < 64.9:
        return "medium"
    if score < 66.4:
        return "critical"
    return "watch"


def partition_plan_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_schema_baselines_for_threshold(items: list[SchemaBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_partition_plan_thresholds_from_baseline(items: list[SchemaBaseline]) -> list[PartitionPlanThreshold]:
    out: list[PartitionPlanThreshold] = []
    for item in items:
        derived = new_partition_plan_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_partition_plan_threshold(item: PartitionPlanThreshold) -> float:
    return batched_schema_estimate_weight(7, True)
