"""Deployment variances: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.metric.scheduled_shadow_metric import (
    ScheduledShadowMetric,
    normalize_scheduled_shadow_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentVarianceStatus(StrEnum):
    """Where a deployment variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeploymentVariance:
    """A deployment variance as the deployment team keeps it."""

    code: str
    label: str
    floor_value: float
    source: str
    updated_at: int
    checksum: str
    sample_rate: float
    status: DeploymentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeploymentVarianceStatus) -> bool:
        match self.status:
            case DeploymentVarianceStatus.DRAFT:
                return next_ == DeploymentVarianceStatus.ACTIVE or next_ == DeploymentVarianceStatus.CLOSED
            case DeploymentVarianceStatus.PENDING:
                return next_ == DeploymentVarianceStatus.SUSPENDED or next_ == DeploymentVarianceStatus.CLOSED
            case DeploymentVarianceStatus.ACTIVE:
                return next_ == DeploymentVarianceStatus.SUSPENDED or next_ == DeploymentVarianceStatus.CLOSED
            case DeploymentVarianceStatus.SUSPENDED:
                match next_:
                    case DeploymentVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) - self.floor_value, 2)

    def copy(self) -> DeploymentVariance:
        return DeploymentVariance(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            source=self.source,
            updated_at=self.updated_at,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_deployment_variance(code: str, label: str) -> DeploymentVariance:
    """Starts a deployment variance in status draft."""
    return DeploymentVariance(
        code=code,
        label=label,
        floor_value=0.0,
        source="",
        updated_at=0,
        checksum="",
        sample_rate=0.0,
        status=DeploymentVarianceStatus.DRAFT,
    )


class DeploymentVarianceRule(Protocol):
    """A rule a deployment variance must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentVariance) -> list[str]: ...


@dataclass
class DeploymentVarianceRequiredSourceRule:
    message: str

    def check(self, item: DeploymentVariance) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentVarianceSourceLengthRule:
    max_length: int

    def check(self, item: DeploymentVariance) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentVarianceFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentVariance) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentVarianceAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: DeploymentVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is above maximum"]
        return []


@dataclass
class DeploymentVarianceChecksumLengthRule:
    max_length: int

    def check(self, item: DeploymentVariance) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentVarianceValidator:
    """Runs every rule of a deployment variance."""

    rules: list[DeploymentVarianceRule]

    def validate(self, item: DeploymentVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_variance_validator() -> DeploymentVarianceValidator:
    return DeploymentVarianceValidator(
        rules=[DeploymentVarianceRequiredSourceRule(message="deployment variance needs this field"), DeploymentVarianceSourceLengthRule(max_length=3600), DeploymentVarianceFloorValueRangeRule(min=4.5, max=4771.0), DeploymentVarianceAllowedChecksumRule(allowed=["default", "legacy", "pending"]), DeploymentVarianceChecksumLengthRule(max_length=32)],
    )


class DeploymentVarianceStore(Protocol):
    """Keeps deployment variances by code."""

    def find(self, code: str) -> DeploymentVariance | None: ...

    def save(self, item: DeploymentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentVariance]: ...


@dataclass
class MemoryDeploymentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentVariance]
    order: list[str]

    def find(self, code: str) -> DeploymentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentVariance) -> None:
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

    def list(self) -> list[DeploymentVariance]:
        out: list[DeploymentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_variance_store() -> DeploymentVarianceStore:
    return MemoryDeploymentVarianceStore(items={}, order=[])


@dataclass
class CachedDeploymentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentVarianceStore
    entries: dict[str, DeploymentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentVariance]:
        return self.inner.list()


def new_cached_deployment_variance_store(
    inner: MemoryDeploymentVarianceStore,
    ttl: int,
    clock: Clock,
) -> DeploymentVarianceStore:
    return CachedDeploymentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentVarianceQuery:
    """Selects deployment variances. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentVariance]) -> list[DeploymentVariance]:
        matched: list[DeploymentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_variances(
    store: DeploymentVarianceStore,
    query: DeploymentVarianceQuery,
) -> list[DeploymentVariance]:
    return query.apply(store.list())


class DeploymentVarianceModifier(Protocol):
    """One step of the deployment variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentVariance, value: float) -> float: ...


@dataclass
class PercentDeploymentVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeploymentVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDeploymentVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDeploymentVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeploymentVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDeploymentVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentVarianceEngine:
    """Runs the deployment variance steps in order and keeps a trace of each."""

    steps: list[DeploymentVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentVariance) -> float:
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

    def evaluate_all(self, items: list[DeploymentVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_variance_engine(flags: Registry) -> DeploymentVarianceEngine:
    return DeploymentVarianceEngine(
        steps=[PercentDeploymentVarianceAdjuster(percent=-10.6), TieredDeploymentVarianceAdjuster(bounds=[1767.0, 3810.0, 6999.0], rates=[1.06, 1.08, 1.0]), MinimumDeploymentVarianceAdjuster(minimum=38.5), CapDeploymentVarianceAdjuster(cap=1074.0), RoundingDeploymentVarianceAdjuster(step=1.0), FlaggedDeploymentVarianceAdjuster(flags=flags, flag="deployment-variance-global", percent=-9.2)],
        trace=[],
        floor=2.6,
        ceiling=54767.9,
    )


@dataclass
class DeploymentVarianceView:
    """How screens and exports show a deployment variance."""

    code_text: str
    label_text: str
    floor_value: str
    source_text: str
    updated_at: str
    checksum: str
    sample_rate: str
    status_label: str


def to_deployment_variance_view(item: DeploymentVariance) -> DeploymentVarianceView:
    return DeploymentVarianceView(
        code_text=item.code,
        label_text=truncate(item.label, 80),
        floor_value=format(item.floor_value, ".2f"),
        source_text=item.source,
        updated_at=str(item.updated_at),
        checksum=truncate(item.checksum, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_variance_views(items: list[DeploymentVariance]) -> list[DeploymentVarianceView]:
    views: list[DeploymentVarianceView] = []
    for item in items:
        views.append(to_deployment_variance_view(item))
    return views


def sum_deployment_variance_view(view: DeploymentVarianceView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_floor_value + float(parsed_updated_at) + parsed_sample_rate


@dataclass
class DeploymentVarianceReport:
    """Totals of deployment variances by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_deployment_variance_report(
    title: str,
    items: list[DeploymentVariance],
    clock: Clock,
) -> DeploymentVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def deployment_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_deployment_variance(score: float) -> str:
    """Names the band a deployment variance score falls in."""
    if score < 32.5:
        return "elevated"
    if score < 83.9:
        return "critical"
    return "high"


def merge_deployment_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_deployment_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_shadow_metrics_for_variance(items: list[ScheduledShadowMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_deployment_variances_from_metric(items: list[ScheduledShadowMetric]) -> list[DeploymentVariance]:
    out: list[DeploymentVariance] = []
    for item in items:
        derived = new_deployment_variance(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_deployment_variance(item: DeploymentVariance) -> str:
    return normalize_scheduled_shadow_metric_code(item.code)
