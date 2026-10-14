"""Rolling tag policy mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingTagPolicyMappingStatus(StrEnum):
    """Where a rolling tag policy mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingTagPolicyMapping:
    """The record of a rolling tag policy mapping and its current status."""

    code: str
    title: str
    threshold: float
    description: str
    visible: bool
    status: RollingTagPolicyMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTagPolicyMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingTagPolicyMappingStatus) -> bool:
        match self.status:
            case RollingTagPolicyMappingStatus.NEW:
                return next_ == RollingTagPolicyMappingStatus.QUEUED or next_ == RollingTagPolicyMappingStatus.RUNNING
            case RollingTagPolicyMappingStatus.QUEUED:
                return next_ == RollingTagPolicyMappingStatus.RUNNING or next_ == RollingTagPolicyMappingStatus.FAILED
            case RollingTagPolicyMappingStatus.RUNNING:
                return next_ == RollingTagPolicyMappingStatus.FAILED
            case RollingTagPolicyMappingStatus.DONE:
                return next_ == RollingTagPolicyMappingStatus.FAILED
        return False

    def move_to(self, next_: RollingTagPolicyMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling tag policy mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> RollingTagPolicyMapping:
        return RollingTagPolicyMapping(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            description=self.description,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_tag_policy_mapping(code: str, title: str) -> RollingTagPolicyMapping:
    """Starts a rolling tag policy mapping in status new."""
    return RollingTagPolicyMapping(
        code=code,
        title=title,
        threshold=0.0,
        description="",
        visible=False,
        status=RollingTagPolicyMappingStatus.NEW,
    )


class RollingTagPolicyMappingRule(Protocol):
    """A rule a rolling tag policy mapping must pass. Check returns its problems, or none."""

    def check(self, item: RollingTagPolicyMapping) -> list[str]: ...


@dataclass
class RollingTagPolicyMappingThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RollingTagPolicyMapping) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTagPolicyMappingCodeLengthRule:
    max_length: int

    def check(self, item: RollingTagPolicyMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTagPolicyMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingTagPolicyMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RollingTagPolicyMappingRequiredCodeRule:
    message: str

    def check(self, item: RollingTagPolicyMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTagPolicyMappingValidator:
    """Runs every rule of a rolling tag policy mapping."""

    rules: list[RollingTagPolicyMappingRule]

    def validate(self, item: RollingTagPolicyMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingTagPolicyMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTagPolicyMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_tag_policy_mapping_validator() -> RollingTagPolicyMappingValidator:
    return RollingTagPolicyMappingValidator(
        rules=[RollingTagPolicyMappingThresholdRangeRule(min=9.6, max=2672.0), RollingTagPolicyMappingCodeLengthRule(max_length=80), RollingTagPolicyMappingAllowedCodeRule(allowed=["strict", "seasonal", "regional"]), RollingTagPolicyMappingRequiredCodeRule(message="rolling tag policy mapping needs this field")],
    )


class RollingTagPolicyMappingStore(Protocol):
    """Keeps rolling tag policy mappings by code."""

    def find(self, code: str) -> RollingTagPolicyMapping | None: ...

    def save(self, item: RollingTagPolicyMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTagPolicyMapping]: ...


@dataclass
class MemoryRollingTagPolicyMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTagPolicyMapping]
    order: list[str]

    def find(self, code: str) -> RollingTagPolicyMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTagPolicyMapping) -> None:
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

    def list(self) -> list[RollingTagPolicyMapping]:
        out: list[RollingTagPolicyMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_tag_policy_mapping_store() -> RollingTagPolicyMappingStore:
    return MemoryRollingTagPolicyMappingStore(items={}, order=[])


@dataclass
class CachedRollingTagPolicyMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTagPolicyMappingStore
    entries: dict[str, RollingTagPolicyMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTagPolicyMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTagPolicyMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTagPolicyMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTagPolicyMapping]:
        return self.inner.list()


def new_cached_rolling_tag_policy_mapping_store(
    inner: MemoryRollingTagPolicyMappingStore,
    ttl: int,
    clock: Clock,
) -> RollingTagPolicyMappingStore:
    return CachedRollingTagPolicyMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingTagPolicyMappingQuery:
    """Selects rolling tag policy mappings. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTagPolicyMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTagPolicyMapping]) -> list[RollingTagPolicyMapping]:
        matched: list[RollingTagPolicyMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_tag_policy_mappings(
    store: RollingTagPolicyMappingStore,
    query: RollingTagPolicyMappingQuery,
) -> list[RollingTagPolicyMapping]:
    return query.apply(store.list())


class RollingTagPolicyMappingAdjuster(Protocol):
    """One step of the rolling tag policy mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float: ...


@dataclass
class TieredRollingTagPolicyMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingTagPolicyMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingTagPolicyMappingThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class CapRollingTagPolicyMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingTagPolicyMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingTagPolicyMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingTagPolicyMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingTagPolicyMappingEngine:
    """Runs the rolling tag policy mapping steps in order and keeps a trace of each."""

    steps: list[RollingTagPolicyMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingTagPolicyMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingTagPolicyMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_tag_policy_mapping_engine() -> RollingTagPolicyMappingEngine:
    return RollingTagPolicyMappingEngine(
        steps=[TieredRollingTagPolicyMappingAdjuster(bounds=[3797.0, 7245.0, 8464.0], rates=[1.17, 0.99, 0.8]), MinimumRollingTagPolicyMappingAdjuster(minimum=41.0), RollingTagPolicyMappingThresholdOffsetAdjuster(weight=1.74), CapRollingTagPolicyMappingAdjuster(cap=1961.0), RoundingRollingTagPolicyMappingAdjuster(step=5.0), PercentRollingTagPolicyMappingAdjuster(percent=-18.9)],
        trace=[],
        floor=3.8,
        ceiling=93548.3,
    )


@dataclass
class RollingTagPolicyMappingView:
    """How screens and exports show a rolling tag policy mapping."""

    code: str
    title: str
    threshold_text: str
    description: str
    visible_text: str
    status_label: str


def to_rolling_tag_policy_mapping_view(item: RollingTagPolicyMapping) -> RollingTagPolicyMappingView:
    return RollingTagPolicyMappingView(
        code=item.code,
        title=truncate(item.title, 40),
        threshold_text=format(item.threshold, ".2f"),
        description=item.description,
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_rolling_tag_policy_mapping_views(items: list[RollingTagPolicyMapping]) -> list[RollingTagPolicyMappingView]:
    views: list[RollingTagPolicyMappingView] = []
    for item in items:
        views.append(to_rolling_tag_policy_mapping_view(item))
    return views


def sum_rolling_tag_policy_mapping_view(view: RollingTagPolicyMappingView) -> float:
    parsed_threshold = float(view.threshold_text)
    return parsed_threshold


@dataclass
class RollingTagPolicyMappingReport:
    """Totals of rolling tag policy mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_tag_policy_mapping_report(
    title: str,
    items: list[RollingTagPolicyMapping],
    clock: Clock,
) -> RollingTagPolicyMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingTagPolicyMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingTagPolicyMappingManager:
    """Moves rolling tag policy mappings through their life cycle and keeps a journal of what it did."""

    store: RollingTagPolicyMappingStore
    validator: RollingTagPolicyMappingValidator
    clock: Clock
    journal: list[str]
    engine: RollingTagPolicyMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling tag policy mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTagPolicyMappingStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling tag policy mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTagPolicyMappingStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling tag policy mapping {code} not found")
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


def new_rolling_tag_policy_mapping_manager(
    store: RollingTagPolicyMappingStore,
    clock: Clock,
) -> RollingTagPolicyMappingManager:
    return RollingTagPolicyMappingManager(
        store=store,
        validator=default_rolling_tag_policy_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_tag_policy_mapping_engine(),
    )


def rolling_tag_policy_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_rolling_tag_policy_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
