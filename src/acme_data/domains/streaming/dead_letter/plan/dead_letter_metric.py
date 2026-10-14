"""Dead letter metrics: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterMetricStatus(StrEnum):
    """Where a dead letter metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeadLetterMetric:
    """A dead letter metric as the dead letter team keeps it."""

    code: str
    name: str
    floor_value: float
    grace_days: int
    expires_at: int
    margin: float
    amount: float
    batch_size: int
    bytes_scanned: int
    column: str
    status: DeadLetterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterMetricStatus) -> bool:
        match self.status:
            case DeadLetterMetricStatus.NEW:
                return next_ == DeadLetterMetricStatus.DONE
            case DeadLetterMetricStatus.QUEUED:
                return next_ == DeadLetterMetricStatus.DONE or next_ == DeadLetterMetricStatus.FAILED
            case DeadLetterMetricStatus.RUNNING:
                return next_ == DeadLetterMetricStatus.DONE
            case DeadLetterMetricStatus.DONE:
                return next_ == DeadLetterMetricStatus.FAILED
        return False

    def move_to(self, next_: DeadLetterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'dead letter metric'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.expires_at) - float(self.batch_size), 2)

    def copy(self) -> DeadLetterMetric:
        return DeadLetterMetric(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            grace_days=self.grace_days,
            expires_at=self.expires_at,
            margin=self.margin,
            amount=self.amount,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_metric(code: str, name: str) -> DeadLetterMetric:
    """Starts a dead letter metric in status new."""
    return DeadLetterMetric(
        code=code,
        name=name,
        floor_value=0.0,
        grace_days=0,
        expires_at=0,
        margin=0.0,
        amount=0.0,
        batch_size=0,
        bytes_scanned=0,
        column="",
        status=DeadLetterMetricStatus.NEW,
    )


class DeadLetterMetricRule(Protocol):
    """A rule a dead letter metric must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterMetric) -> list[str]: ...


@dataclass
class DeadLetterMetricColumnLengthRule:
    max_length: int

    def check(self, item: DeadLetterMetric) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterMetricAllowedColumnRule:
    allowed: list[str]

    def check(self, item: DeadLetterMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is out of range"]
        return []


@dataclass
class DeadLetterMetricNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterMetricExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterMetric) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterMetricFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterMetric) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterMetricMarginRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterMetric) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterMetricValidator:
    """Runs every rule of a dead letter metric."""

    rules: list[DeadLetterMetricRule]

    def validate(self, item: DeadLetterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_metric_validator() -> DeadLetterMetricValidator:
    return DeadLetterMetricValidator(
        rules=[DeadLetterMetricColumnLengthRule(max_length=255), DeadLetterMetricAllowedColumnRule(allowed=[]), DeadLetterMetricNameLengthRule(max_length=80), DeadLetterMetricExpiresAtRangeRule(min=64, max=1000), DeadLetterMetricFloorValueRangeRule(min=9.6, max=4506.0), DeadLetterMetricMarginRangeRule(min=9.7, max=1271.0)],
    )


class DeadLetterMetricStore(Protocol):
    """Keeps dead letter metrics by code."""

    def find(self, code: str) -> DeadLetterMetric | None: ...

    def save(self, item: DeadLetterMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterMetric]: ...


@dataclass
class MemoryDeadLetterMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterMetric]
    order: list[str]

    def find(self, code: str) -> DeadLetterMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterMetric) -> None:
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

    def list(self) -> list[DeadLetterMetric]:
        out: list[DeadLetterMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_metric_store() -> DeadLetterMetricStore:
    return MemoryDeadLetterMetricStore(items={}, order=[])


@dataclass
class CachedDeadLetterMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterMetricStore
    entries: dict[str, DeadLetterMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterMetric]:
        return self.inner.list()


def new_cached_dead_letter_metric_store(
    inner: MemoryDeadLetterMetricStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterMetricStore:
    return CachedDeadLetterMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterMetricQuery:
    """Selects dead letter metrics. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterMetric]) -> list[DeadLetterMetric]:
        matched: list[DeadLetterMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_metrics(store: DeadLetterMetricStore, query: DeadLetterMetricQuery) -> list[DeadLetterMetric]:
    return query.apply(store.list())


class DeadLetterMetricModifier(Protocol):
    """One step of the dead letter metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterMetric, value: float) -> float: ...


@dataclass
class DeadLetterMetricGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: DeadLetterMetric, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapDeadLetterMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDeadLetterMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeadLetterMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDeadLetterMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeadLetterMetricEngine:
    """Runs the dead letter metric steps in order and keeps a trace of each."""

    steps: list[DeadLetterMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterMetric) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[DeadLetterMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_metric_engine() -> DeadLetterMetricEngine:
    return DeadLetterMetricEngine(
        steps=[DeadLetterMetricGraceDaysOffsetAdjuster(weight=0.05), CapDeadLetterMetricAdjuster(cap=24104.0), PercentDeadLetterMetricAdjuster(percent=-10.5), MinimumDeadLetterMetricAdjuster(minimum=2.5), TieredDeadLetterMetricAdjuster(bounds=[13.0, 6533.0, 7476.0], rates=[0.95, 1.06, 1.2])],
        trace=[],
        floor=4.4,
        ceiling=79749.1,
    )


@dataclass
class DeadLetterMetricView:
    """How screens and exports show a dead letter metric."""

    code: str
    name: str
    floor_value: str
    grace_days: str
    expires_at_text: str
    margin_text: str
    amount: str
    batch_size: str
    bytes_scanned: str
    column: str
    status_label: str


def to_dead_letter_metric_view(item: DeadLetterMetric) -> DeadLetterMetricView:
    return DeadLetterMetricView(
        code=item.code,
        name=item.name,
        floor_value=format(item.floor_value, ".2f"),
        grace_days=str(item.grace_days),
        expires_at_text=str(item.expires_at),
        margin_text=format(item.margin, ".2f"),
        amount=format(item.amount, ".2f"),
        batch_size=str(item.batch_size),
        bytes_scanned=str(item.bytes_scanned),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_metric_views(items: list[DeadLetterMetric]) -> list[DeadLetterMetricView]:
    views: list[DeadLetterMetricView] = []
    for item in items:
        views.append(to_dead_letter_metric_view(item))
    return views


def sum_dead_letter_metric_view(view: DeadLetterMetricView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_grace_days = int(view.grace_days)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_floor_value + float(parsed_grace_days) + float(parsed_expires_at)


@dataclass
class DeadLetterMetricReport:
    """Totals of dead letter metrics by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dead_letter_metric_report(
    title: str,
    items: list[DeadLetterMetric],
    clock: Clock,
) -> DeadLetterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dead_letter_metric_code(code: str) -> str:
    """Puts a dead letter metric code in its canonical DLM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLM-"):
        return clean
    return f"DLM-{clean.replace(' ', '-')}"


def probe_dead_letter_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_dead_letter_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
