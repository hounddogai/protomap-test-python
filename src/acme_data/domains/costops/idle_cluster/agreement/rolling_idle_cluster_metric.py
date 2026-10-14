"""Rolling idle cluster metrics: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingIdleClusterMetricStatus(StrEnum):
    """Where a rolling idle cluster metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingIdleClusterMetric:
    """The record of a rolling idle cluster metric and its current status."""

    code: str
    title: str
    discount: float
    batch_size: int
    weight: float
    revision: int
    bytes_scanned: int
    currency: str
    status: RollingIdleClusterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIdleClusterMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingIdleClusterMetricStatus) -> bool:
        match self.status:
            case RollingIdleClusterMetricStatus.IDLE:
                match next_:
                    case RollingIdleClusterMetricStatus.READY:
                        return True
                return False
            case RollingIdleClusterMetricStatus.WARMING:
                return next_ == RollingIdleClusterMetricStatus.READY or next_ == RollingIdleClusterMetricStatus.DRAINING
            case RollingIdleClusterMetricStatus.READY:
                match next_:
                    case RollingIdleClusterMetricStatus.DRAINING:
                        return True
                return False
            case RollingIdleClusterMetricStatus.DRAINING:
                return next_ == RollingIdleClusterMetricStatus.STOPPED
        return False

    def move_to(self, next_: RollingIdleClusterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling idle cluster metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(self.weight * float(self.bytes_scanned), 2)

    def copy(self) -> RollingIdleClusterMetric:
        return RollingIdleClusterMetric(
            code=self.code,
            title=self.title,
            discount=self.discount,
            batch_size=self.batch_size,
            weight=self.weight,
            revision=self.revision,
            bytes_scanned=self.bytes_scanned,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_idle_cluster_metric(code: str, title: str) -> RollingIdleClusterMetric:
    """Starts a rolling idle cluster metric in status idle."""
    return RollingIdleClusterMetric(
        code=code,
        title=title,
        discount=0.0,
        batch_size=0,
        weight=0.0,
        revision=0,
        bytes_scanned=0,
        currency="",
        status=RollingIdleClusterMetricStatus.IDLE,
    )


class RollingIdleClusterMetricRule(Protocol):
    """A rule a rolling idle cluster metric must pass. Check returns its problems, or none."""

    def check(self, item: RollingIdleClusterMetric) -> list[str]: ...


@dataclass
class RollingIdleClusterMetricCodePrefixRule:
    prefix: str

    def check(self, item: RollingIdleClusterMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingIdleClusterMetricRequiredCodeRule:
    message: str

    def check(self, item: RollingIdleClusterMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIdleClusterMetricRequiredTitleRule:
    message: str

    def check(self, item: RollingIdleClusterMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIdleClusterMetricTitleLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterMetricCodeLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterMetricValidator:
    """Runs every rule of a rolling idle cluster metric."""

    rules: list[RollingIdleClusterMetricRule]

    def validate(self, item: RollingIdleClusterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingIdleClusterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIdleClusterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_idle_cluster_metric_validator() -> RollingIdleClusterMetricValidator:
    return RollingIdleClusterMetricValidator(
        rules=[RollingIdleClusterMetricCodePrefixRule(prefix="OPS"), RollingIdleClusterMetricRequiredCodeRule(message="rolling idle cluster metric needs this field"), RollingIdleClusterMetricRequiredTitleRule(message="rolling idle cluster metric needs an entry"), RollingIdleClusterMetricTitleLengthRule(max_length=255), RollingIdleClusterMetricCodeLengthRule(max_length=32)],
    )


class RollingIdleClusterMetricStore(Protocol):
    """Keeps rolling idle cluster metrics by code."""

    def find(self, code: str) -> RollingIdleClusterMetric | None: ...

    def save(self, item: RollingIdleClusterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingIdleClusterMetric]: ...


@dataclass
class MemoryRollingIdleClusterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingIdleClusterMetric]
    order: list[str]

    def find(self, code: str) -> RollingIdleClusterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingIdleClusterMetric) -> None:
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

    def list(self) -> list[RollingIdleClusterMetric]:
        out: list[RollingIdleClusterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_idle_cluster_metric_store() -> RollingIdleClusterMetricStore:
    return MemoryRollingIdleClusterMetricStore(items={}, order=[])


@dataclass
class CachedRollingIdleClusterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingIdleClusterMetricStore
    entries: dict[str, RollingIdleClusterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingIdleClusterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingIdleClusterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingIdleClusterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingIdleClusterMetric]:
        return self.inner.list()


def new_cached_rolling_idle_cluster_metric_store(
    inner: MemoryRollingIdleClusterMetricStore,
    ttl: int,
    clock: Clock,
) -> RollingIdleClusterMetricStore:
    return CachedRollingIdleClusterMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingIdleClusterMetricQuery:
    """Selects rolling idle cluster metrics. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingIdleClusterMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingIdleClusterMetric]) -> list[RollingIdleClusterMetric]:
        matched: list[RollingIdleClusterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_idle_cluster_metrics(
    store: RollingIdleClusterMetricStore,
    query: RollingIdleClusterMetricQuery,
) -> list[RollingIdleClusterMetric]:
    return query.apply(store.list())


class RollingIdleClusterMetricStep(Protocol):
    """One step of the rolling idle cluster metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingIdleClusterMetric, value: float) -> float: ...


@dataclass
class MinimumRollingIdleClusterMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingIdleClusterMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRollingIdleClusterMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingIdleClusterMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingIdleClusterMetricBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: RollingIdleClusterMetric, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TieredRollingIdleClusterMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingIdleClusterMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingIdleClusterMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingIdleClusterMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingIdleClusterMetricEngine:
    """Runs the rolling idle cluster metric steps in order and keeps a trace of each."""

    steps: list[RollingIdleClusterMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingIdleClusterMetric) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingIdleClusterMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_idle_cluster_metric_engine() -> RollingIdleClusterMetricEngine:
    return RollingIdleClusterMetricEngine(
        steps=[MinimumRollingIdleClusterMetricAdjuster(minimum=3.8), RoundingRollingIdleClusterMetricAdjuster(step=0.1), RollingIdleClusterMetricBatchSizeOffsetAdjuster(weight=0.03), TieredRollingIdleClusterMetricAdjuster(bounds=[2209.0, 3771.0, 7811.0], rates=[1.19, 1.08, 0.94]), PercentRollingIdleClusterMetricAdjuster(percent=-12.6)],
        trace=[],
        floor=2.2,
        ceiling=18060.9,
    )


@dataclass
class RollingIdleClusterMetricView:
    """How screens and exports show a rolling idle cluster metric."""

    code: str
    title: str
    discount: str
    batch_size_text: str
    weight_text: str
    revision: str
    bytes_scanned: str
    currency_text: str
    status_label: str


def to_rolling_idle_cluster_metric_view(item: RollingIdleClusterMetric) -> RollingIdleClusterMetricView:
    return RollingIdleClusterMetricView(
        code=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        batch_size_text=str(item.batch_size),
        weight_text=format(item.weight, ".2f"),
        revision=str(item.revision),
        bytes_scanned=str(item.bytes_scanned),
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_idle_cluster_metric_views(
    items: list[RollingIdleClusterMetric],
) -> list[RollingIdleClusterMetricView]:
    views: list[RollingIdleClusterMetricView] = []
    for item in items:
        views.append(to_rolling_idle_cluster_metric_view(item))
    return views


def sum_rolling_idle_cluster_metric_view(view: RollingIdleClusterMetricView) -> float:
    parsed_discount = float(view.discount)
    parsed_batch_size = int(view.batch_size_text)
    parsed_weight = float(view.weight_text)
    return parsed_discount + float(parsed_batch_size) + parsed_weight


def rolling_idle_cluster_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_rolling_idle_cluster_metric_code(code: str) -> str:
    """Puts a rolling idle cluster metric code in its canonical RICM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RICM-"):
        return clean
    return f"RICM-{clean.replace(' ', '-')}"


def probe_rolling_idle_cluster_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-idle-cluster-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
