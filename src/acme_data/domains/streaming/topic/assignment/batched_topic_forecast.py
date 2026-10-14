"""Batched topic forecasts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedTopicForecastStatus(StrEnum):
    """Where a batched topic forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedTopicForecast:
    """A batched topic forecast as the topic team keeps it."""

    code: str
    title: str
    revision: int
    updated_at: int
    visible: bool
    freshness_hours: int
    quantity: int
    watermark: int
    approved: bool
    reviewer: str
    owner_id: str
    status: BatchedTopicForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTopicForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedTopicForecastStatus) -> bool:
        match self.status:
            case BatchedTopicForecastStatus.PROPOSED:
                return next_ == BatchedTopicForecastStatus.APPROVED
            case BatchedTopicForecastStatus.APPROVED:
                return next_ == BatchedTopicForecastStatus.REJECTED or next_ == BatchedTopicForecastStatus.WITHDRAWN
            case BatchedTopicForecastStatus.REJECTED:
                match next_:
                    case BatchedTopicForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedTopicForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched topic forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.revision) + float(self.updated_at), 2)

    def copy(self) -> BatchedTopicForecast:
        return BatchedTopicForecast(
            code=self.code,
            title=self.title,
            revision=self.revision,
            updated_at=self.updated_at,
            visible=self.visible,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            watermark=self.watermark,
            approved=self.approved,
            reviewer=self.reviewer,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_topic_forecast(code: str, title: str) -> BatchedTopicForecast:
    """Starts a batched topic forecast in status proposed."""
    return BatchedTopicForecast(
        code=code,
        title=title,
        revision=0,
        updated_at=0,
        visible=False,
        freshness_hours=0,
        quantity=0,
        watermark=0,
        approved=False,
        reviewer="",
        owner_id="",
        status=BatchedTopicForecastStatus.PROPOSED,
    )


class BatchedTopicForecastRule(Protocol):
    """A rule a batched topic forecast must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTopicForecast) -> list[str]: ...


@dataclass
class BatchedTopicForecastQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedTopicForecast) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class BatchedTopicForecastUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedTopicForecast) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedTopicForecastReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedTopicForecast) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTopicForecastValidator:
    """Runs every rule of a batched topic forecast."""

    rules: list[BatchedTopicForecastRule]

    def validate(self, item: BatchedTopicForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedTopicForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTopicForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_topic_forecast_validator() -> BatchedTopicForecastValidator:
    return BatchedTopicForecastValidator(
        rules=[BatchedTopicForecastQuantityRangeRule(min=120, max=86400), BatchedTopicForecastUpdatedAtRangeRule(min=16, max=86400), BatchedTopicForecastReviewerLengthRule(max_length=32)],
    )


class BatchedTopicForecastStore(Protocol):
    """Keeps batched topic forecasts by code."""

    def find(self, code: str) -> BatchedTopicForecast | None: ...

    def save(self, item: BatchedTopicForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTopicForecast]: ...


@dataclass
class MemoryBatchedTopicForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTopicForecast]
    order: list[str]

    def find(self, code: str) -> BatchedTopicForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTopicForecast) -> None:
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

    def list(self) -> list[BatchedTopicForecast]:
        out: list[BatchedTopicForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_topic_forecast_store() -> BatchedTopicForecastStore:
    return MemoryBatchedTopicForecastStore(items={}, order=[])


@dataclass
class CachedBatchedTopicForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTopicForecastStore
    entries: dict[str, BatchedTopicForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTopicForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTopicForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTopicForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTopicForecast]:
        return self.inner.list()


def new_cached_batched_topic_forecast_store(
    inner: MemoryBatchedTopicForecastStore,
    ttl: int,
    clock: Clock,
) -> BatchedTopicForecastStore:
    return CachedBatchedTopicForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTopicForecastQuery:
    """Selects batched topic forecasts. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTopicForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTopicForecast]) -> list[BatchedTopicForecast]:
        matched: list[BatchedTopicForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_topic_forecasts(
    store: BatchedTopicForecastStore,
    query: BatchedTopicForecastQuery,
) -> list[BatchedTopicForecast]:
    return query.apply(store.list())


class BatchedTopicForecastFactor(Protocol):
    """One step of the batched topic forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTopicForecast, value: float) -> float: ...


@dataclass
class FlaggedBatchedTopicForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedTopicForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedTopicForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedTopicForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleBatchedTopicForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedTopicForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedTopicForecastWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: BatchedTopicForecast, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentBatchedTopicForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedTopicForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedTopicForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedTopicForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedTopicForecastEngine:
    """Runs the batched topic forecast steps in order and keeps a trace of each."""

    steps: list[BatchedTopicForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedTopicForecast) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[BatchedTopicForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_topic_forecast_engine(flags: Registry) -> BatchedTopicForecastEngine:
    return BatchedTopicForecastEngine(
        steps=[FlaggedBatchedTopicForecastAdjuster(flags=flags, flag="batched-topic-forecast-batched", percent=-0.5), CapBatchedTopicForecastAdjuster(cap=44434.0), TitleBatchedTopicForecastAdjuster(factors={"north": 1.01}), BatchedTopicForecastWatermarkOffsetAdjuster(weight=0.77), PercentBatchedTopicForecastAdjuster(percent=-5.9), RoundingBatchedTopicForecastAdjuster(step=0.1)],
        trace=[],
        floor=0.9,
        ceiling=97153.5,
    )


@dataclass
class BatchedTopicForecastView:
    """How screens and exports show a batched topic forecast."""

    code: str
    title_text: str
    revision_text: str
    updated_at: str
    visible: str
    freshness_hours: str
    quantity: str
    watermark: str
    approved: str
    reviewer: str
    owner_id: str
    status_label: str


def to_batched_topic_forecast_view(item: BatchedTopicForecast) -> BatchedTopicForecastView:
    return BatchedTopicForecastView(
        code=item.code,
        title_text=item.title,
        revision_text=str(item.revision),
        updated_at=str(item.updated_at),
        visible=f"{item.visible}",
        freshness_hours=str(item.freshness_hours),
        quantity=str(item.quantity),
        watermark=str(item.watermark),
        approved=f"{item.approved}",
        reviewer=item.reviewer,
        owner_id=truncate(item.owner_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_batched_topic_forecast_views(items: list[BatchedTopicForecast]) -> list[BatchedTopicForecastView]:
    views: list[BatchedTopicForecastView] = []
    for item in items:
        views.append(to_batched_topic_forecast_view(item))
    return views


def sum_batched_topic_forecast_view(view: BatchedTopicForecastView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_updated_at = int(view.updated_at)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_revision) + float(parsed_updated_at) + float(parsed_freshness_hours)


@dataclass
class BatchedTopicForecastReport:
    """Totals of batched topic forecasts by title."""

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


def build_batched_topic_forecast_report(
    title: str,
    items: list[BatchedTopicForecast],
    clock: Clock,
) -> BatchedTopicForecastReport:
    groups: dict[str, list[BatchedTopicForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedTopicForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return BatchedTopicForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedTopicForecastDesk:
    """Moves batched topic forecasts through their life cycle and keeps a journal of what it did."""

    store: BatchedTopicForecastStore
    validator: BatchedTopicForecastValidator
    clock: Clock
    journal: list[str]
    engine: BatchedTopicForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched topic forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedTopicForecastStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched topic forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedTopicForecastStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched topic forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_topic_forecast_desk(
    store: BatchedTopicForecastStore,
    clock: Clock,
    flags: Registry,
) -> BatchedTopicForecastDesk:
    return BatchedTopicForecastDesk(
        store=store,
        validator=default_batched_topic_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_topic_forecast_engine(flags),
    )


def batched_topic_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_batched_topic_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
