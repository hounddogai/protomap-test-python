"""Deployment metrics: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentMetricStatus(StrEnum):
    """Where a deployment metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeploymentMetric:
    """The record of a deployment metric and its current status."""

    code: str
    title: str
    minimum: float
    rate: float
    cost: float
    amount: float
    description: str
    source: str
    channel: str
    null_ratio: float
    status: DeploymentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeploymentMetricStatus) -> bool:
        match self.status:
            case DeploymentMetricStatus.OPEN:
                return next_ == DeploymentMetricStatus.RESOLVED
            case DeploymentMetricStatus.IN_REVIEW:
                return next_ == DeploymentMetricStatus.ARCHIVED
            case DeploymentMetricStatus.RESOLVED:
                return next_ == DeploymentMetricStatus.ARCHIVED
            case DeploymentMetricStatus.REOPENED:
                return next_ == DeploymentMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: DeploymentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.null_ratio + self.cost, 2)

    def copy(self) -> DeploymentMetric:
        return DeploymentMetric(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            rate=self.rate,
            cost=self.cost,
            amount=self.amount,
            description=self.description,
            source=self.source,
            channel=self.channel,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_deployment_metric(code: str, title: str) -> DeploymentMetric:
    """Starts a deployment metric in status open."""
    return DeploymentMetric(
        code=code,
        title=title,
        minimum=0.0,
        rate=0.0,
        cost=0.0,
        amount=0.0,
        description="",
        source="",
        channel="",
        null_ratio=0.0,
        status=DeploymentMetricStatus.OPEN,
    )


class DeploymentMetricRule(Protocol):
    """A rule a deployment metric must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentMetric) -> list[str]: ...


@dataclass
class DeploymentMetricRequiredCodeRule:
    message: str

    def check(self, item: DeploymentMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentMetricRequiredDescriptionRule:
    message: str

    def check(self, item: DeploymentMetric) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentMetricCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentMetricValidator:
    """Runs every rule of a deployment metric."""

    rules: list[DeploymentMetricRule]

    def validate(self, item: DeploymentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_metric_validator() -> DeploymentMetricValidator:
    return DeploymentMetricValidator(
        rules=[DeploymentMetricRequiredCodeRule(message="deployment metric needs this field"), DeploymentMetricRequiredDescriptionRule(message="deployment metric needs a value"), DeploymentMetricCodePrefixRule(prefix="REF")],
    )


class DeploymentMetricStore(Protocol):
    """Keeps deployment metrics by code."""

    def find(self, code: str) -> DeploymentMetric | None: ...

    def save(self, item: DeploymentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentMetric]: ...


@dataclass
class MemoryDeploymentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentMetric]
    order: list[str]

    def find(self, code: str) -> DeploymentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentMetric) -> None:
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

    def list(self) -> list[DeploymentMetric]:
        out: list[DeploymentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_metric_store() -> DeploymentMetricStore:
    return MemoryDeploymentMetricStore(items={}, order=[])


@dataclass
class CachedDeploymentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentMetricStore
    entries: dict[str, DeploymentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentMetric]:
        return self.inner.list()


def new_cached_deployment_metric_store(
    inner: MemoryDeploymentMetricStore,
    ttl: int,
    clock: Clock,
) -> DeploymentMetricStore:
    return CachedDeploymentMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentMetricQuery:
    """Selects deployment metrics. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentMetric) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentMetric]) -> list[DeploymentMetric]:
        matched: list[DeploymentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_metrics(store: DeploymentMetricStore, query: DeploymentMetricQuery) -> list[DeploymentMetric]:
    return query.apply(store.list())


class DeploymentMetricAdjuster(Protocol):
    """One step of the deployment metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentMetric, value: float) -> float: ...


@dataclass
class FlaggedDeploymentMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentMetricMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: DeploymentMetric, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredDeploymentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDeploymentMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentMetricEngine:
    """Runs the deployment metric steps in order and keeps a trace of each."""

    steps: list[DeploymentMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentMetric) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[DeploymentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_metric_engine(flags: Registry) -> DeploymentMetricEngine:
    return DeploymentMetricEngine(
        steps=[FlaggedDeploymentMetricAdjuster(flags=flags, flag="deployment-metric-global", percent=-2.8), DeploymentMetricMinimumOffsetAdjuster(weight=0.68), TieredDeploymentMetricAdjuster(bounds=[4336.0, 8537.0, 9813.0], rates=[0.91, 1.06, 1.08]), CapDeploymentMetricAdjuster(cap=43696.0), PercentDeploymentMetricAdjuster(percent=2.6), RoundingDeploymentMetricAdjuster(step=5.0)],
        trace=[],
        floor=0.1,
        ceiling=10208.6,
    )


@dataclass
class DeploymentMetricWorkflow:
    """Moves deployment metrics through their life cycle and keeps a journal of what it did."""

    store: DeploymentMetricStore
    validator: DeploymentMetricValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment metric {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_deployment_metric_workflow(
    store: DeploymentMetricStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentMetricWorkflow:
    return DeploymentMetricWorkflow(
        store=store,
        validator=default_deployment_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_metric_engine(flags),
    )


def normalize_deployment_metric_code(code: str) -> str:
    """Puts a deployment metric code in its canonical DM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DM-"):
        return clean
    return f"DM-{clean.replace(' ', '-')}"


def deployment_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_deployment_metric(score: float) -> str:
    """Names the band a deployment metric score falls in."""
    if score < 2.7:
        return "critical"
    if score < 20.2:
        return "low"
    if score < 51.0:
        return "watch"
    if score < 64.8:
        return "ok"
    return "elevated"


def deployment_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
