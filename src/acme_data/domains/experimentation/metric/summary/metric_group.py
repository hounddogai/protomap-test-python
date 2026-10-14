"""Metric groups: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.digest.analysis_target import AnalysisTarget, analysis_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class MetricGroupStatus(StrEnum):
    """Where a metric group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricGroup:
    """A metric group. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    timezone: str
    threshold: float
    pinned: bool
    checksum: str
    locale: str
    status: MetricGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricGroupStatus) -> bool:
        match self.status:
            case MetricGroupStatus.NEW:
                match next_:
                    case MetricGroupStatus.RUNNING | MetricGroupStatus.DONE:
                        return True
                return False
            case MetricGroupStatus.QUEUED:
                match next_:
                    case MetricGroupStatus.RUNNING:
                        return True
                return False
            case MetricGroupStatus.RUNNING:
                return next_ == MetricGroupStatus.DONE or next_ == MetricGroupStatus.FAILED
            case MetricGroupStatus.DONE:
                match next_:
                    case MetricGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric group'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.threshold * float(self.limit), 2)

    def copy(self) -> MetricGroup:
        return MetricGroup(
            code=self.code,
            label=self.label,
            limit=self.limit,
            timezone=self.timezone,
            threshold=self.threshold,
            pinned=self.pinned,
            checksum=self.checksum,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_metric_group(code: str, label: str) -> MetricGroup:
    """Starts a metric group in status new."""
    return MetricGroup(
        code=code,
        label=label,
        limit=0,
        timezone="",
        threshold=0.0,
        pinned=False,
        checksum="",
        locale="",
        status=MetricGroupStatus.NEW,
    )


class MetricGroupRule(Protocol):
    """A rule a metric group must pass. Check returns its problems, or none."""

    def check(self, item: MetricGroup) -> list[str]: ...


@dataclass
class MetricGroupRequiredLabelRule:
    message: str

    def check(self, item: MetricGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricGroupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: MetricGroup) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class MetricGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: MetricGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class MetricGroupCodePrefixRule:
    prefix: str

    def check(self, item: MetricGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricGroupRequiredChecksumRule:
    message: str

    def check(self, item: MetricGroup) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricGroupPinnedGuardRule:
    limit: int

    def check(self, item: MetricGroup) -> list[str]:
        if item.pinned and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while pinned"]
        return []


@dataclass
class MetricGroupValidator:
    """Runs every rule of a metric group."""

    rules: list[MetricGroupRule]

    def validate(self, item: MetricGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_group_validator() -> MetricGroupValidator:
    return MetricGroupValidator(
        rules=[MetricGroupRequiredLabelRule(message="metric group needs a value"), MetricGroupThresholdRangeRule(min=8.6, max=1190.2), MetricGroupAllowedLabelRule(allowed=[]), MetricGroupCodePrefixRule(prefix="Q"), MetricGroupRequiredChecksumRule(message="metric group needs this field"), MetricGroupPinnedGuardRule(limit=255)],
    )


class MetricGroupStore(Protocol):
    """Keeps metric groups by code."""

    def find(self, code: str) -> MetricGroup | None: ...

    def save(self, item: MetricGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricGroup]: ...


@dataclass
class MemoryMetricGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricGroup]
    order: list[str]

    def find(self, code: str) -> MetricGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricGroup) -> None:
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

    def list(self) -> list[MetricGroup]:
        out: list[MetricGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_group_store() -> MetricGroupStore:
    return MemoryMetricGroupStore(items={}, order=[])


@dataclass
class CachedMetricGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricGroupStore
    entries: dict[str, MetricGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricGroup]:
        return self.inner.list()


def new_cached_metric_group_store(inner: MemoryMetricGroupStore, ttl: int, clock: Clock) -> MetricGroupStore:
    return CachedMetricGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricGroupQuery:
    """Selects metric groups. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricGroup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricGroup]) -> list[MetricGroup]:
        matched: list[MetricGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_groups(store: MetricGroupStore, query: MetricGroupQuery) -> list[MetricGroup]:
    return query.apply(store.list())


class MetricGroupFactor(Protocol):
    """One step of the metric group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricGroup, value: float) -> float: ...


@dataclass
class LocaleMetricGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: MetricGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredMetricGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedMetricGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMetricGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMetricGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricGroupEngine:
    """Runs the metric group steps in order and keeps a trace of each."""

    steps: list[MetricGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricGroup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_group_engine(flags: Registry) -> MetricGroupEngine:
    return MetricGroupEngine(
        steps=[LocaleMetricGroupAdjuster(factors={"east": 0.93}), TieredMetricGroupAdjuster(bounds=[1125.0, 1529.0, 2433.0], rates=[1.17, 1.04, 1.03]), FlaggedMetricGroupAdjuster(flags=flags, flag="metric-group-global", percent=7.3), RoundingMetricGroupAdjuster(step=0.5), CapMetricGroupAdjuster(cap=28179.0)],
        trace=[],
        floor=2.4,
        ceiling=11769.1,
    )


@dataclass
class MetricGroupView:
    """How screens and exports show a metric group."""

    code: str
    label_text: str
    limit: str
    timezone_text: str
    threshold: str
    pinned: str
    checksum: str
    locale: str
    status_label: str


def to_metric_group_view(item: MetricGroup) -> MetricGroupView:
    return MetricGroupView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 120),
        limit=str(item.limit),
        timezone_text=item.timezone,
        threshold=format(item.threshold, ".2f"),
        pinned=f"{item.pinned}",
        checksum=item.checksum,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_metric_group_views(items: list[MetricGroup]) -> list[MetricGroupView]:
    views: list[MetricGroupView] = []
    for item in items:
        views.append(to_metric_group_view(item))
    return views


def sum_metric_group_view(view: MetricGroupView) -> float:
    parsed_limit = int(view.limit)
    parsed_threshold = float(view.threshold)
    return float(parsed_limit) + parsed_threshold


@dataclass
class MetricGroupCoordinator:
    """Moves metric groups through their life cycle and keeps a journal of what it did."""

    store: MetricGroupStore
    validator: MetricGroupValidator
    clock: Clock
    journal: list[str]
    engine: MetricGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric group {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric group {code} not found")
        result = self.engine.evaluate(item)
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


def new_metric_group_coordinator(store: MetricGroupStore, clock: Clock, flags: Registry) -> MetricGroupCoordinator:
    return MetricGroupCoordinator(
        store=store,
        validator=default_metric_group_validator(),
        clock=clock,
        journal=[],
        engine=default_metric_group_engine(flags),
    )


def metric_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_metric_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_analysis_targets_for_group(items: list[AnalysisTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_metric_groups_from_target(items: list[AnalysisTarget]) -> list[MetricGroup]:
    out: list[MetricGroup] = []
    for item in items:
        derived = new_metric_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_metric_group(item: MetricGroup) -> str:
    return analysis_target_bucket(item.projected_exposure())
