"""Rolling measure metrics: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.template.lenient_measure_policy import normalize_lenient_measure_policy_code
from acme_data.domains.semantic.measure.template.lenient_measure_template import LenientMeasureTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingMeasureMetricStatus(StrEnum):
    """Where a rolling measure metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingMeasureMetric:
    """The record of a rolling measure metric and its current status."""

    code: str
    title: str
    batch_size: int
    floor_value: float
    discount: float
    priority: int
    owner_id: str
    status: RollingMeasureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureMetricStatus) -> bool:
        match self.status:
            case RollingMeasureMetricStatus.DRAFT:
                return next_ == RollingMeasureMetricStatus.PENDING or next_ == RollingMeasureMetricStatus.CLOSED
            case RollingMeasureMetricStatus.PENDING:
                return next_ == RollingMeasureMetricStatus.ACTIVE or next_ == RollingMeasureMetricStatus.SUSPENDED
            case RollingMeasureMetricStatus.ACTIVE:
                return next_ == RollingMeasureMetricStatus.SUSPENDED or next_ == RollingMeasureMetricStatus.CLOSED
            case RollingMeasureMetricStatus.SUSPENDED:
                return next_ == RollingMeasureMetricStatus.CLOSED
        return False

    def move_to(self, next_: RollingMeasureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(self.discount + self.floor_value, 2)

    def copy(self) -> RollingMeasureMetric:
        return RollingMeasureMetric(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            discount=self.discount,
            priority=self.priority,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_measure_metric(code: str, title: str) -> RollingMeasureMetric:
    """Starts a rolling measure metric in status draft."""
    return RollingMeasureMetric(
        code=code,
        title=title,
        batch_size=0,
        floor_value=0.0,
        discount=0.0,
        priority=0,
        owner_id="",
        status=RollingMeasureMetricStatus.DRAFT,
    )


class RollingMeasureMetricRule(Protocol):
    """A rule a rolling measure metric must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasureMetric) -> list[str]: ...


@dataclass
class RollingMeasureMetricCodeLengthRule:
    max_length: int

    def check(self, item: RollingMeasureMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureMetricDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RollingMeasureMetric) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMeasureMetricCodePrefixRule:
    prefix: str

    def check(self, item: RollingMeasureMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMeasureMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingMeasureMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class RollingMeasureMetricRequiredTitleRule:
    message: str

    def check(self, item: RollingMeasureMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMeasureMetricValidator:
    """Runs every rule of a rolling measure metric."""

    rules: list[RollingMeasureMetricRule]

    def validate(self, item: RollingMeasureMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingMeasureMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasureMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_metric_validator() -> RollingMeasureMetricValidator:
    return RollingMeasureMetricValidator(
        rules=[RollingMeasureMetricCodeLengthRule(max_length=86400), RollingMeasureMetricDiscountRangeRule(min=7.9, max=776.1), RollingMeasureMetricCodePrefixRule(prefix="OPS"), RollingMeasureMetricAllowedTitleRule(allowed=["batched"]), RollingMeasureMetricRequiredTitleRule(message="rolling measure metric needs this field")],
    )


class RollingMeasureMetricStore(Protocol):
    """Keeps rolling measure metrics by code."""

    def find(self, code: str) -> RollingMeasureMetric | None: ...

    def save(self, item: RollingMeasureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMeasureMetric]: ...


@dataclass
class MemoryRollingMeasureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMeasureMetric]
    order: list[str]

    def find(self, code: str) -> RollingMeasureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMeasureMetric) -> None:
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

    def list(self) -> list[RollingMeasureMetric]:
        out: list[RollingMeasureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_measure_metric_store() -> RollingMeasureMetricStore:
    return MemoryRollingMeasureMetricStore(items={}, order=[])


@dataclass
class CachedRollingMeasureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMeasureMetricStore
    entries: dict[str, RollingMeasureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMeasureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMeasureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMeasureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMeasureMetric]:
        return self.inner.list()


def new_cached_rolling_measure_metric_store(
    inner: MemoryRollingMeasureMetricStore,
    ttl: int,
    clock: Clock,
) -> RollingMeasureMetricStore:
    return CachedRollingMeasureMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMeasureMetricQuery:
    """Selects rolling measure metrics. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMeasureMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMeasureMetric]) -> list[RollingMeasureMetric]:
        matched: list[RollingMeasureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_measure_metrics(
    store: RollingMeasureMetricStore,
    query: RollingMeasureMetricQuery,
) -> list[RollingMeasureMetric]:
    return query.apply(store.list())


class RollingMeasureMetricModifier(Protocol):
    """One step of the rolling measure metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMeasureMetric, value: float) -> float: ...


@dataclass
class FlaggedRollingMeasureMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingMeasureMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingMeasureMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMeasureMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingMeasureMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingMeasureMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingMeasureMetricDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: RollingMeasureMetric, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapRollingMeasureMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMeasureMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingMeasureMetricEngine:
    """Runs the rolling measure metric steps in order and keeps a trace of each."""

    steps: list[RollingMeasureMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingMeasureMetric) -> float:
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

    def evaluate_all(self, items: list[RollingMeasureMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_measure_metric_engine(flags: Registry) -> RollingMeasureMetricEngine:
    return RollingMeasureMetricEngine(
        steps=[FlaggedRollingMeasureMetricAdjuster(flags=flags, flag="rolling-measure-metric-strict", percent=0.6), MinimumRollingMeasureMetricAdjuster(minimum=39.8), TitleRollingMeasureMetricAdjuster(factors={"central": 1.17, "east": 1.34}), RollingMeasureMetricDiscountOffsetAdjuster(weight=1.31), CapRollingMeasureMetricAdjuster(cap=25527.0)],
        trace=[],
        floor=4.2,
        ceiling=81402.4,
    )


@dataclass
class RollingMeasureMetricView:
    """How screens and exports show a rolling measure metric."""

    code_text: str
    title: str
    batch_size: str
    floor_value: str
    discount: str
    priority: str
    owner_id_text: str
    status_label: str


def to_rolling_measure_metric_view(item: RollingMeasureMetric) -> RollingMeasureMetricView:
    return RollingMeasureMetricView(
        code_text=truncate(item.code, 40),
        title=item.title,
        batch_size=str(item.batch_size),
        floor_value=format(item.floor_value, ".2f"),
        discount=format(item.discount, ".2f"),
        priority=str(item.priority),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_measure_metric_views(items: list[RollingMeasureMetric]) -> list[RollingMeasureMetricView]:
    views: list[RollingMeasureMetricView] = []
    for item in items:
        views.append(to_rolling_measure_metric_view(item))
    return views


def sum_rolling_measure_metric_view(view: RollingMeasureMetricView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_floor_value = float(view.floor_value)
    parsed_discount = float(view.discount)
    return float(parsed_batch_size) + parsed_floor_value + parsed_discount


@dataclass
class RollingMeasureMetricReport:
    """Totals of rolling measure metrics by title."""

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


def build_rolling_measure_metric_report(
    title: str,
    items: list[RollingMeasureMetric],
    clock: Clock,
) -> RollingMeasureMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingMeasureMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingMeasureMetricWorkflow:
    """Moves rolling measure metrics through their life cycle and keeps a journal of what it did."""

    store: RollingMeasureMetricStore
    validator: RollingMeasureMetricValidator
    clock: Clock
    journal: list[str]
    engine: RollingMeasureMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMeasureMetricStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMeasureMetricStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure metric {code} not found")
        result = self.engine.price(item)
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


def new_rolling_measure_metric_workflow(
    store: RollingMeasureMetricStore,
    clock: Clock,
    flags: Registry,
) -> RollingMeasureMetricWorkflow:
    return RollingMeasureMetricWorkflow(
        store=store,
        validator=default_rolling_measure_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_measure_metric_engine(flags),
    )


def probe_rolling_measure_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-measure-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_measure_metric(score: float) -> str:
    """Names the band a rolling measure metric score falls in."""
    if score < 7.5:
        return "ok"
    if score < 82.8:
        return "watch"
    if score < 95.1:
        return "high"
    return "medium"


def rolling_measure_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_measure_templates_for_metric(items: list[LenientMeasureTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_measure_metrics_from_template(items: list[LenientMeasureTemplate]) -> list[RollingMeasureMetric]:
    out: list[RollingMeasureMetric] = []
    for item in items:
        derived = new_rolling_measure_metric(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_rolling_measure_metric(item: RollingMeasureMetric) -> str:
    return normalize_lenient_measure_policy_code(item.code)
