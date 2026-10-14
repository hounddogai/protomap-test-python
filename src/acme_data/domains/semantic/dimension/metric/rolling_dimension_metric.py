"""Rolling dimension metrics: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollingDimensionMetricStatus(StrEnum):
    """Where a rolling dimension metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingDimensionMetric:
    """A rolling dimension metric. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    maximum: float
    limit: int
    floor_value: float
    job_id: str
    attributes: dict[str, str]
    amount: float
    ratio: float
    status: RollingDimensionMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDimensionMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingDimensionMetricStatus) -> bool:
        match self.status:
            case RollingDimensionMetricStatus.DRAFT:
                return next_ == RollingDimensionMetricStatus.ACTIVE or next_ == RollingDimensionMetricStatus.SUSPENDED
            case RollingDimensionMetricStatus.PENDING:
                match next_:
                    case RollingDimensionMetricStatus.ACTIVE:
                        return True
                return False
            case RollingDimensionMetricStatus.ACTIVE:
                return next_ == RollingDimensionMetricStatus.CLOSED
            case RollingDimensionMetricStatus.SUSPENDED:
                match next_:
                    case RollingDimensionMetricStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingDimensionMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dimension metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling dimension metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.limit) + self.floor_value, 2)

    def copy(self) -> RollingDimensionMetric:
        return RollingDimensionMetric(
            code=self.code,
            label=self.label,
            name=self.name,
            maximum=self.maximum,
            limit=self.limit,
            floor_value=self.floor_value,
            job_id=self.job_id,
            attributes=self.attributes,
            amount=self.amount,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_dimension_metric(code: str, label: str) -> RollingDimensionMetric:
    """Starts a rolling dimension metric in status draft."""
    return RollingDimensionMetric(
        code=code,
        label=label,
        name="",
        maximum=0.0,
        limit=0,
        floor_value=0.0,
        job_id="",
        attributes={},
        amount=0.0,
        ratio=0.0,
        status=RollingDimensionMetricStatus.DRAFT,
    )


class RollingDimensionMetricRule(Protocol):
    """A rule a rolling dimension metric must pass. Check returns its problems, or none."""

    def check(self, item: RollingDimensionMetric) -> list[str]: ...


@dataclass
class RollingDimensionMetricRequiredNameRule:
    message: str

    def check(self, item: RollingDimensionMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDimensionMetricJobIdLengthRule:
    max_length: int

    def check(self, item: RollingDimensionMetric) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDimensionMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingDimensionMetric) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RollingDimensionMetricLabelLengthRule:
    max_length: int

    def check(self, item: RollingDimensionMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDimensionMetricNameLengthRule:
    max_length: int

    def check(self, item: RollingDimensionMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDimensionMetricRequiredLabelRule:
    message: str

    def check(self, item: RollingDimensionMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDimensionMetricValidator:
    """Runs every rule of a rolling dimension metric."""

    rules: list[RollingDimensionMetricRule]

    def validate(self, item: RollingDimensionMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingDimensionMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDimensionMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_dimension_metric_validator() -> RollingDimensionMetricValidator:
    return RollingDimensionMetricValidator(
        rules=[RollingDimensionMetricRequiredNameRule(message="rolling dimension metric needs a value"), RollingDimensionMetricJobIdLengthRule(max_length=255), RollingDimensionMetricMaximumRangeRule(min=2.4, max=2261.5), RollingDimensionMetricLabelLengthRule(max_length=1000), RollingDimensionMetricNameLengthRule(max_length=80), RollingDimensionMetricRequiredLabelRule(message="rolling dimension metric needs this field")],
    )


class RollingDimensionMetricStore(Protocol):
    """Keeps rolling dimension metrics by code."""

    def find(self, code: str) -> RollingDimensionMetric | None: ...

    def save(self, item: RollingDimensionMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDimensionMetric]: ...


@dataclass
class MemoryRollingDimensionMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDimensionMetric]
    order: list[str]

    def find(self, code: str) -> RollingDimensionMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDimensionMetric) -> None:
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

    def list(self) -> list[RollingDimensionMetric]:
        out: list[RollingDimensionMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_dimension_metric_store() -> RollingDimensionMetricStore:
    return MemoryRollingDimensionMetricStore(items={}, order=[])


@dataclass
class CachedRollingDimensionMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDimensionMetricStore
    entries: dict[str, RollingDimensionMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDimensionMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDimensionMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDimensionMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDimensionMetric]:
        return self.inner.list()


def new_cached_rolling_dimension_metric_store(
    inner: MemoryRollingDimensionMetricStore,
    ttl: int,
    clock: Clock,
) -> RollingDimensionMetricStore:
    return CachedRollingDimensionMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDimensionMetricQuery:
    """Selects rolling dimension metrics. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDimensionMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDimensionMetric]) -> list[RollingDimensionMetric]:
        matched: list[RollingDimensionMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_dimension_metrics(
    store: RollingDimensionMetricStore,
    query: RollingDimensionMetricQuery,
) -> list[RollingDimensionMetric]:
    return query.apply(store.list())


class RollingDimensionMetricFactor(Protocol):
    """One step of the rolling dimension metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDimensionMetric, value: float) -> float: ...


@dataclass
class MinimumRollingDimensionMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDimensionMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelRollingDimensionMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingDimensionMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingDimensionMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDimensionMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingDimensionMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDimensionMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingDimensionMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDimensionMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingDimensionMetricEngine:
    """Runs the rolling dimension metric steps in order and keeps a trace of each."""

    steps: list[RollingDimensionMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingDimensionMetric) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[RollingDimensionMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_dimension_metric_engine() -> RollingDimensionMetricEngine:
    return RollingDimensionMetricEngine(
        steps=[MinimumRollingDimensionMetricAdjuster(minimum=34.8), LabelRollingDimensionMetricAdjuster(factors={"online": 1.21, "west": 1.16, "north": 0.85}), CapRollingDimensionMetricAdjuster(cap=43928.0), RoundingRollingDimensionMetricAdjuster(step=0.05), TieredRollingDimensionMetricAdjuster(bounds=[1262.0, 2148.0, 3635.0, 4710.0], rates=[1.05, 0.97, 1.17, 1.19])],
        trace=[],
        floor=3.4,
        ceiling=96933.2,
    )


@dataclass
class RollingDimensionMetricView:
    """How screens and exports show a rolling dimension metric."""

    code_text: str
    label: str
    name_text: str
    maximum_text: str
    limit: str
    floor_value_text: str
    job_id: str
    amount_text: str
    ratio_text: str
    status_label: str


def to_rolling_dimension_metric_view(item: RollingDimensionMetric) -> RollingDimensionMetricView:
    return RollingDimensionMetricView(
        code_text=item.code,
        label=item.label,
        name_text=item.name,
        maximum_text=format(item.maximum, ".2f"),
        limit=str(item.limit),
        floor_value_text=format(item.floor_value, ".2f"),
        job_id=item.job_id,
        amount_text=format(item.amount, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_dimension_metric_views(items: list[RollingDimensionMetric]) -> list[RollingDimensionMetricView]:
    views: list[RollingDimensionMetricView] = []
    for item in items:
        views.append(to_rolling_dimension_metric_view(item))
    return views


def sum_rolling_dimension_metric_view(view: RollingDimensionMetricView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_limit = int(view.limit)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_maximum + float(parsed_limit) + parsed_floor_value


def rolling_dimension_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_dimension_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_rolling_dimension_metric(score: float) -> str:
    """Names the band a rolling dimension metric score falls in."""
    if score < 64.5:
        return "minimal"
    if score < 65.7:
        return "elevated"
    if score < 66.0:
        return "medium"
    if score < 83.6:
        return "high"
    return "low"


def rolling_dimension_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82826.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82826.0:
            break
        spent += amount
        accepted += 1
    return accepted
