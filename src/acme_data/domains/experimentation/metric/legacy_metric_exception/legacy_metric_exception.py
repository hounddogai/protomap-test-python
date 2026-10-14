"""Legacy metric exceptions: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.segment.experiment_budget import experiment_budget_bucket
from acme_data.domains.experimentation.experiment.segment.experiment_quota import ExperimentQuota
from acme_data.domains.experimentation.variant.variant_override.capped_variant_override import (
    capped_variant_override_weight,
)
from acme_data.domains.experimentation.variant.variant_override.fallback_variant_variance import (
    FallbackVariantVariance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyMetricExceptionStatus(StrEnum):
    """Where a legacy metric exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyMetricException:
    """The record of a legacy metric exception and its current status."""

    code: str
    label: str
    ends_at: int
    visible: bool
    owner_id: str
    batch_size: int
    title: str
    status: LegacyMetricExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMetricExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyMetricExceptionStatus) -> bool:
        match self.status:
            case LegacyMetricExceptionStatus.NEW:
                match next_:
                    case LegacyMetricExceptionStatus.QUEUED | LegacyMetricExceptionStatus.FAILED:
                        return True
                return False
            case LegacyMetricExceptionStatus.QUEUED:
                match next_:
                    case LegacyMetricExceptionStatus.DONE:
                        return True
                return False
            case LegacyMetricExceptionStatus.RUNNING:
                return next_ == LegacyMetricExceptionStatus.DONE
            case LegacyMetricExceptionStatus.DONE:
                match next_:
                    case LegacyMetricExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMetricExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy metric exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) + float(self.ends_at), 2)

    def copy(self) -> LegacyMetricException:
        return LegacyMetricException(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            visible=self.visible,
            owner_id=self.owner_id,
            batch_size=self.batch_size,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_metric_exception(code: str, label: str) -> LegacyMetricException:
    """Starts a legacy metric exception in status new."""
    return LegacyMetricException(
        code=code,
        label=label,
        ends_at=0,
        visible=False,
        owner_id="",
        batch_size=0,
        title="",
        status=LegacyMetricExceptionStatus.NEW,
    )


class LegacyMetricExceptionRule(Protocol):
    """A rule a legacy metric exception must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMetricException) -> list[str]: ...


@dataclass
class LegacyMetricExceptionRequiredTitleRule:
    message: str

    def check(self, item: LegacyMetricException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricExceptionRequiredCodeRule:
    message: str

    def check(self, item: LegacyMetricException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMetricExceptionTitleLengthRule:
    max_length: int

    def check(self, item: LegacyMetricException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMetricExceptionValidator:
    """Runs every rule of a legacy metric exception."""

    rules: list[LegacyMetricExceptionRule]

    def validate(self, item: LegacyMetricException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMetricException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMetricException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_metric_exception_validator() -> LegacyMetricExceptionValidator:
    return LegacyMetricExceptionValidator(
        rules=[LegacyMetricExceptionRequiredTitleRule(message="legacy metric exception needs this field"), LegacyMetricExceptionRequiredCodeRule(message="legacy metric exception needs this field"), LegacyMetricExceptionTitleLengthRule(max_length=255)],
    )


class LegacyMetricExceptionStore(Protocol):
    """Keeps legacy metric exceptions by code."""

    def find(self, code: str) -> LegacyMetricException | None: ...

    def save(self, item: LegacyMetricException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMetricException]: ...


@dataclass
class MemoryLegacyMetricExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMetricException]
    order: list[str]

    def find(self, code: str) -> LegacyMetricException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMetricException) -> None:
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

    def list(self) -> list[LegacyMetricException]:
        out: list[LegacyMetricException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_metric_exception_store() -> LegacyMetricExceptionStore:
    return MemoryLegacyMetricExceptionStore(items={}, order=[])


@dataclass
class CachedLegacyMetricExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMetricExceptionStore
    entries: dict[str, LegacyMetricException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMetricException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMetricException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMetricException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMetricException]:
        return self.inner.list()


def new_cached_legacy_metric_exception_store(
    inner: MemoryLegacyMetricExceptionStore,
    ttl: int,
    clock: Clock,
) -> LegacyMetricExceptionStore:
    return CachedLegacyMetricExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMetricExceptionQuery:
    """Selects legacy metric exceptions. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMetricException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMetricException]) -> list[LegacyMetricException]:
        matched: list[LegacyMetricException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_metric_exceptions(
    store: LegacyMetricExceptionStore,
    query: LegacyMetricExceptionQuery,
) -> list[LegacyMetricException]:
    return query.apply(store.list())


class LegacyMetricExceptionStep(Protocol):
    """One step of the legacy metric exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMetricException, value: float) -> float: ...


@dataclass
class LegacyMetricExceptionEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LegacyMetricException, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumLegacyMetricExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyMetricException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyMetricExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyMetricException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyMetricExceptionEngine:
    """Runs the legacy metric exception steps in order and keeps a trace of each."""

    steps: list[LegacyMetricExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyMetricException) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LegacyMetricException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_metric_exception_engine() -> LegacyMetricExceptionEngine:
    return LegacyMetricExceptionEngine(
        steps=[LegacyMetricExceptionEndsAtOffsetAdjuster(weight=0.38), MinimumLegacyMetricExceptionAdjuster(minimum=5.4), PercentLegacyMetricExceptionAdjuster(percent=20.0)],
        trace=[],
        floor=2.6,
        ceiling=70333.3,
    )


@dataclass
class LegacyMetricExceptionReport:
    """Totals of legacy metric exceptions by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_metric_exception_report(
    title: str,
    items: list[LegacyMetricException],
    clock: Clock,
) -> LegacyMetricExceptionReport:
    groups: dict[str, list[LegacyMetricException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyMetricException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LegacyMetricExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_metric_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30335.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30335.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_metric_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_metric_exception(score: float) -> str:
    """Names the band a legacy metric exception score falls in."""
    if score < 7.9:
        return "minimal"
    if score < 48.4:
        return "critical"
    if score < 51.1:
        return "elevated"
    return "high"


def summarize_experiment_quotas_for_exception(items: list[ExperimentQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_metric_exceptions_from_quota(items: list[ExperimentQuota]) -> list[LegacyMetricException]:
    out: list[LegacyMetricException] = []
    for item in items:
        derived = new_legacy_metric_exception(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_legacy_metric_exception(item: LegacyMetricException) -> str:
    return experiment_budget_bucket(item.projected_exposure())


def summarize_fallback_variant_variances_for_exception(items: list[FallbackVariantVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_legacy_metric_exceptions_from_variance(
    items: list[FallbackVariantVariance],
) -> list[LegacyMetricException]:
    out: list[LegacyMetricException] = []
    for item in items:
        derived = new_legacy_metric_exception(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_legacy_metric_exception(item: LegacyMetricException) -> float:
    return capped_variant_override_weight(7, True)
