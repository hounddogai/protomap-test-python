"""Regional training run baselines: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.budget.primary_deployment_budget import PrimaryDeploymentBudget
from acme_data.domains.mlops.deployment.budget.tiered_deployment_summary import classify_tiered_deployment_summary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalTrainingRunBaselineStatus(StrEnum):
    """Where a regional training run baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalTrainingRunBaseline:
    """The record of a regional training run baseline and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    threshold: float
    unit: str
    duration_minutes: int
    margin: float
    status: RegionalTrainingRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTrainingRunBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalTrainingRunBaselineStatus) -> bool:
        match self.status:
            case RegionalTrainingRunBaselineStatus.IDLE:
                match next_:
                    case RegionalTrainingRunBaselineStatus.WARMING | RegionalTrainingRunBaselineStatus.READY:
                        return True
                return False
            case RegionalTrainingRunBaselineStatus.WARMING:
                match next_:
                    case RegionalTrainingRunBaselineStatus.READY | RegionalTrainingRunBaselineStatus.STOPPED:
                        return True
                return False
            case RegionalTrainingRunBaselineStatus.READY:
                match next_:
                    case RegionalTrainingRunBaselineStatus.DRAINING | RegionalTrainingRunBaselineStatus.STOPPED:
                        return True
                return False
            case RegionalTrainingRunBaselineStatus.DRAINING:
                return next_ == RegionalTrainingRunBaselineStatus.STOPPED
        return False

    def move_to(self, next_: RegionalTrainingRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional training run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.margin + self.threshold, 2)

    def copy(self) -> RegionalTrainingRunBaseline:
        return RegionalTrainingRunBaseline(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            threshold=self.threshold,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_training_run_baseline(code: str, title: str) -> RegionalTrainingRunBaseline:
    """Starts a regional training run baseline in status idle."""
    return RegionalTrainingRunBaseline(
        code=code,
        title=title,
        attributes={},
        threshold=0.0,
        unit="",
        duration_minutes=0,
        margin=0.0,
        status=RegionalTrainingRunBaselineStatus.IDLE,
    )


class RegionalTrainingRunBaselineRule(Protocol):
    """A rule a regional training run baseline must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]: ...


@dataclass
class RegionalTrainingRunBaselineUnitLengthRule:
    max_length: int

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTrainingRunBaselineRequiredTitleRule:
    message: str

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunBaselineRequiredUnitRule:
    message: str

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunBaselineRequiredCodeRule:
    message: str

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTrainingRunBaselineThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTrainingRunBaselineDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTrainingRunBaseline) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RegionalTrainingRunBaselineValidator:
    """Runs every rule of a regional training run baseline."""

    rules: list[RegionalTrainingRunBaselineRule]

    def validate(self, item: RegionalTrainingRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTrainingRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTrainingRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_training_run_baseline_validator() -> RegionalTrainingRunBaselineValidator:
    return RegionalTrainingRunBaselineValidator(
        rules=[RegionalTrainingRunBaselineUnitLengthRule(max_length=16), RegionalTrainingRunBaselineRequiredTitleRule(message="regional training run baseline needs this field"), RegionalTrainingRunBaselineRequiredUnitRule(message="regional training run baseline needs this field"), RegionalTrainingRunBaselineRequiredCodeRule(message="regional training run baseline needs a value"), RegionalTrainingRunBaselineThresholdRangeRule(min=7.9, max=3070.4), RegionalTrainingRunBaselineDurationMinutesRangeRule(min=80, max=255)],
    )


class RegionalTrainingRunBaselineStore(Protocol):
    """Keeps regional training run baselines by code."""

    def find(self, code: str) -> RegionalTrainingRunBaseline | None: ...

    def save(self, item: RegionalTrainingRunBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTrainingRunBaseline]: ...


@dataclass
class MemoryRegionalTrainingRunBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTrainingRunBaseline]
    order: list[str]

    def find(self, code: str) -> RegionalTrainingRunBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTrainingRunBaseline) -> None:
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

    def list(self) -> list[RegionalTrainingRunBaseline]:
        out: list[RegionalTrainingRunBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_training_run_baseline_store() -> RegionalTrainingRunBaselineStore:
    return MemoryRegionalTrainingRunBaselineStore(items={}, order=[])


@dataclass
class CachedRegionalTrainingRunBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTrainingRunBaselineStore
    entries: dict[str, RegionalTrainingRunBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTrainingRunBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTrainingRunBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTrainingRunBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTrainingRunBaseline]:
        return self.inner.list()


def new_cached_regional_training_run_baseline_store(
    inner: MemoryRegionalTrainingRunBaselineStore,
    ttl: int,
    clock: Clock,
) -> RegionalTrainingRunBaselineStore:
    return CachedRegionalTrainingRunBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTrainingRunBaselineQuery:
    """Selects regional training run baselines. Empty fields match all."""

    unit: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTrainingRunBaseline) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTrainingRunBaseline]) -> list[RegionalTrainingRunBaseline]:
        matched: list[RegionalTrainingRunBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_training_run_baselines(
    store: RegionalTrainingRunBaselineStore,
    query: RegionalTrainingRunBaselineQuery,
) -> list[RegionalTrainingRunBaseline]:
    return query.apply(store.list())


@dataclass
class RegionalTrainingRunBaselineView:
    """How screens and exports show a regional training run baseline."""

    code: str
    title_text: str
    threshold_text: str
    unit: str
    duration_minutes: str
    margin: str
    status_label: str


def to_regional_training_run_baseline_view(item: RegionalTrainingRunBaseline) -> RegionalTrainingRunBaselineView:
    return RegionalTrainingRunBaselineView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 80),
        threshold_text=format(item.threshold, ".2f"),
        unit=item.unit,
        duration_minutes=str(item.duration_minutes),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_training_run_baseline_views(
    items: list[RegionalTrainingRunBaseline],
) -> list[RegionalTrainingRunBaselineView]:
    views: list[RegionalTrainingRunBaselineView] = []
    for item in items:
        views.append(to_regional_training_run_baseline_view(item))
    return views


def sum_regional_training_run_baseline_view(view: RegionalTrainingRunBaselineView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_margin = float(view.margin)
    return parsed_threshold + float(parsed_duration_minutes) + parsed_margin


def merge_regional_training_run_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_training_run_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-training-run-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_training_run_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def regional_training_run_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_deployment_budgets_for_baseline(items: list[PrimaryDeploymentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_regional_training_run_baselines_from_budget(
    items: list[PrimaryDeploymentBudget],
) -> list[RegionalTrainingRunBaseline]:
    out: list[RegionalTrainingRunBaseline] = []
    for item in items:
        derived = new_regional_training_run_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_regional_training_run_baseline(item: RegionalTrainingRunBaseline) -> str:
    return classify_tiered_deployment_summary(item.adjusted_load())
